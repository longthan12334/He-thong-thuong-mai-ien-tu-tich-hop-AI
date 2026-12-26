using System.Text;
using System.Text.Json;
using AutoMapper;
using Ecommerce.BLL.Interfaces;
using Ecommerce.Common.DTOs;
using Ecommerce.Common.Entities;
using Ecommerce.DAL.Interfaces;
using Microsoft.EntityFrameworkCore;
using Microsoft.Extensions.Caching.Memory;
using Microsoft.Extensions.Configuration;
using Microsoft.Extensions.Logging;

namespace Ecommerce.BLL.Services;

public class StoreService : IStoreService
{
    private readonly IUnitOfWork _unitOfWork;
    private readonly IMapper _mapper;

    public StoreService(IUnitOfWork unitOfWork, IMapper mapper)
    {
        _unitOfWork = unitOfWork;
        _mapper = mapper;
    }

    public async Task<List<StoreDto>> GetAllStoresAsync(string? brand = null)
    {
        var stores = string.IsNullOrWhiteSpace(brand)
            ? await _unitOfWork.Stores.GetAllAsync()
            : await _unitOfWork.Stores.FindAsync(s => s.BrandId.ToLower() == brand.ToLower().Trim());
        return _mapper.Map<List<StoreDto>>(stores);
    }

    public async Task<StoreDto?> GetStoreByCodeAsync(string storeCode)
    {
        var store = (await _unitOfWork.Stores.FindAsync(s => s.StoreCode.ToLower() == storeCode.ToLower())).FirstOrDefault();
        return store != null ? _mapper.Map<StoreDto>(store) : null;
    }

    public async Task<StoreDto?> UpdateStoreAsync(string storeCode, UpdateStoreDto dto)
    {
        var store = (await _unitOfWork.Stores.FindAsync(s => s.StoreCode.ToLower() == storeCode.ToLower())).FirstOrDefault();
        if (store == null) return null;

        if (!string.IsNullOrWhiteSpace(dto.StoreName)) store.StoreName = dto.StoreName;
        if (!string.IsNullOrWhiteSpace(dto.StoreType)) store.StoreType = dto.StoreType;
        if (!string.IsNullOrWhiteSpace(dto.City)) store.City = dto.City;
        if (!string.IsNullOrWhiteSpace(dto.Country)) store.Country = dto.Country;
        if (!string.IsNullOrWhiteSpace(dto.Address)) store.Address = dto.Address;
        if (!string.IsNullOrWhiteSpace(dto.Phone)) store.Phone = dto.Phone;
        if (!string.IsNullOrWhiteSpace(dto.Email)) store.Email = dto.Email;
        if (!string.IsNullOrWhiteSpace(dto.OperatingHours)) store.OperatingHours = dto.OperatingHours;
        if (!string.IsNullOrWhiteSpace(dto.ImageUrl)) store.ImageUrl = dto.ImageUrl;
        store.UpdatedAt = DateTime.UtcNow;

        _unitOfWork.Stores.Update(store);
        await _unitOfWork.SaveChangesAsync();
        return _mapper.Map<StoreDto>(store);
    }

    public async Task<StoreProfileDto?> GetStoreProfileAsync(string brandOrSellerId)
    {
        int? sellerId = int.TryParse(brandOrSellerId, out int sid) ? sid : null;
        string brand = brandOrSellerId.ToLower().Trim();

        // 1. Tìm thông tin User/Seller thực tế từ bảng Users
        var user = sellerId.HasValue
            ? await _unitOfWork.Users.GetByIdAsync(sellerId.Value)
            : (await _unitOfWork.Users.FindAsync(u => u.Email.ToLower().StartsWith(brand + "@") || u.FullName.ToLower().Contains(brand))).FirstOrDefault();

        int targetSellerId = user?.Id ?? (sellerId ?? 0);
        string brandName = user?.FullName ?? (char.ToUpper(brand[0]) + brand.Substring(1) + " Official Flagship");
        string emailPrefix = (user?.Email ?? brand).Split('@')[0].ToLower();

        // 2. Tính toán chỉ số sản phẩm và đánh giá thực tế 100% từ bảng Products
        var products = targetSellerId > 0
            ? await _unitOfWork.Products.FindAsync(p => p.SellerId == targetSellerId)
            : await _unitOfWork.Products.FindAsync(p => p.Name.ToLower().Contains(brand));

        var prodList = products.ToList();
        int totalProds = prodList.Count;
        double avgRating = totalProds > 0 ? Math.Round(prodList.Average(p => (double)p.Rating), 1) : 5.0;
        int totalReviews = totalProds > 0 ? prodList.Sum(p => p.ReviewCount) : 0;

        // Tính tồn kho thực tế từ bảng ProductVariants
        int totalStock = prodList.Sum(p => p.StockQuantity);
        if (totalStock == 0 && totalProds > 0)
        {
            var pIds = prodList.Select(p => p.Id).ToList();
            var variants = await _unitOfWork.ProductVariants.FindAsync(v => pIds.Contains(v.ProductId));
            totalStock = variants.Sum(v => v.StockQuantity);
        }

        // 3. Lấy danh sách Boutique thực tế từ bảng Stores trong DB
        var boutiques = (await _unitOfWork.Stores.FindAsync(s => s.BrandId.ToLower() == emailPrefix || s.BrandId.ToLower() == brand)).ToList();

        // 4. Mã viết tắt
        string brandCode = brand.Length >= 2 ? brand.Substring(0, 2).ToUpper() : brand.ToUpper();
        if (brand.Contains("gucci")) brandCode = "GG";
        else if (brand.Contains("dior")) brandCode = "CD";
        else if (brand.Contains("chanel")) brandCode = "CC";
        else if (brand.Contains("louisvuitton") || brand.Contains("vuitton")) brandCode = "LV";
        else if (brand.Contains("prada")) brandCode = "PR";
        else if (brand.Contains("balenciaga")) brandCode = "BL";
        else if (brand.Contains("adidas")) brandCode = "ADI";
        else if (brand.Contains("nike")) brandCode = "NK";

        string slogan = $"Gian hàng chính hãng {brandName} phân phối trực tiếp tại Aethelgard Mall";

        return new StoreProfileDto
        {
            SellerId = targetSellerId,
            BrandId = emailPrefix,
            BrandName = brandName,
            BrandCode = brandCode,
            Slogan = slogan,
            Rating = avgRating,
            ReviewCount = totalReviews,
            TotalProducts = totalProds,
            TotalStock = totalStock,
            BoutiqueCount = boutiques.Count,
            AvatarUrl = user?.AvatarUrl,
            CoverBannerUrl = user?.CoverBannerUrl,
            Boutiques = _mapper.Map<List<StoreDto>>(boutiques)
        };
    }
}


public class AIService : IAIService
{
    private readonly IUnitOfWork _unitOfWork;
    private readonly IConfiguration? _configuration;
    private readonly ILogger<AIService>? _logger;
    private readonly IMemoryCache? _cache;
    private static readonly HttpClient DefaultHttpClient = new() { Timeout = TimeSpan.FromSeconds(30) };
    private readonly HttpClient _httpClient;

    public AIService(
        IUnitOfWork unitOfWork,
        IConfiguration? configuration = null,
        ILogger<AIService>? logger = null,
        IMemoryCache? cache = null,
        HttpClient? httpClient = null)
    {
        _unitOfWork = unitOfWork;
        _configuration = configuration;
        _logger = logger;
        _cache = cache;
        _httpClient = httpClient ?? DefaultHttpClient;
    }

    private sealed record CandidateProductRow(
        int Id,
        int SellerId,
        int CategoryId,
        string? CategoryName,
        string Name,
        string? CollectionName,
        decimal BasePrice,
        string ImageUrl,
        double Rating);

    private sealed class GeminiOutfitPayload
    {
        public string? Advice { get; set; }
        public List<int>? RecommendedProductIds { get; set; }
    }

    public async Task<OutfitRecommendationResponseDto?> GenerateOutfitRecommendationAsync(string query, int? productId = null, CancellationToken cancellationToken = default)
    {
        cancellationToken.ThrowIfCancellationRequested();
        var normalizedQuery = (query ?? string.Empty).Trim().ToLowerInvariant();
        var cacheKey = $"ai_outfit_v2_{productId ?? 0}_{normalizedQuery}";

        if (_cache != null && _cache.TryGetValue(cacheKey, out OutfitRecommendationResponseDto? cached) && cached != null)
        {
            _logger?.LogInformation("Hit AI Cache cho key '{CacheKey}'", cacheKey);
            return cached;
        }

        Product? product = null;
        if (productId.HasValue)
        {
            product = await _unitOfWork.Products.GetByIdAsync(productId.Value);
            if (product == null)
            {
                return null;
            }
        }

        var candidates = await SelectOutfitCandidatesAsync(product, normalizedQuery, cancellationToken);
        var candidateById = candidates.ToDictionary(c => c.Id);

        var apiKey = Environment.GetEnvironmentVariable("GEMINI_API_KEY")
                     ?? _configuration?["Gemini:ApiKey"];
        var model = _configuration?["Gemini:Model"] ?? "gemini-3-flash-preview";

        if (!string.IsNullOrWhiteSpace(apiKey))
        {
            try
            {
                var promptBuilder = new StringBuilder();
                promptBuilder.AppendLine("Bạn là Aethelgard AI Stylist - trợ lý cố vấn thời trang cá nhân của sàn thương mại điện tử xa xỉ Aethelgard Shopping Mall.");
                promptBuilder.AppendLine("Bạn am hiểu sâu sắc về văn hóa thời trang cao cấp (Luxury, Haute Couture, Streetwear, Smart Casual, Old Money).");
                if (product != null)
                {
                    promptBuilder.AppendLine($"Sản phẩm khách hàng đang xem: '{product.Name}'.");
                    if (!string.IsNullOrEmpty(product.CollectionName)) promptBuilder.AppendLine($"- Bộ sưu tập/Thương hiệu: {product.CollectionName}");
                    promptBuilder.AppendLine($"- Giá bán: {product.BasePrice:N0} đ");
                    if (!string.IsNullOrEmpty(product.Description)) promptBuilder.AppendLine($"- Mô tả: {product.Description}");
                }

                promptBuilder.AppendLine($"Yêu cầu / Dịp mặc của khách hàng: \"{(string.IsNullOrWhiteSpace(query) ? "Tư vấn phối đồ hoàn chỉnh" : query)}\"");

                if (candidates.Count > 0)
                {
                    promptBuilder.AppendLine();
                    promptBuilder.AppendLine("DANH SÁCH SẢN PHẨM CÓ SẴN TRONG KHO (chỉ được chọn sản phẩm từ danh sách ID dưới đây):");
                    foreach (var c in candidates)
                    {
                        promptBuilder.AppendLine($"- ID={c.Id} | Danh mục: {c.CategoryName ?? $"Nhóm {c.CategoryId}"} | Tên: {c.Name} | Giá: {c.BasePrice:N0} đ");
                    }
                    promptBuilder.AppendLine();
                    promptBuilder.AppendLine("YÊU CẦU TRẢ LỜI:");
                    promptBuilder.AppendLine("1. Chọn từ 2 đến 3 sản phẩm phù hợp nhất trong danh sách trên (ưu tiên khác danh mục nhau) để phối thành set đồ ăn ý với yêu cầu và dịp mặc của khách.");
                    promptBuilder.AppendLine("2. Viết lời tư vấn (advice) 2-4 câu bằng tiếng Việt sang trọng, tinh tế, nhắc tự nhiên tên các sản phẩm đã chọn và lý giải cách phối màu sắc/phom dáng.");
                    promptBuilder.AppendLine("3. Trả về DUY NHẤT một chuỗi JSON hợp lệ (không bọc markdown ```json) đúng cấu trúc:");
                    promptBuilder.AppendLine("{\"advice\": \"Lời tư vấn phối đồ...\", \"recommendedProductIds\": [123, 456, 789]}");
                }
                else
                {
                    promptBuilder.AppendLine("Hướng dẫn trả lời:");
                    promptBuilder.AppendLine("- Đưa ra lời tư vấn phong cách tinh tế, lịch thiệp, sang trọng, gợi ý cách phối trang phục, màu sắc và phụ kiện đi kèm.");
                    promptBuilder.AppendLine("- Ngắn gọn 2-4 câu bằng tiếng Việt. Trả về JSON: {\"advice\": \"...\", \"recommendedProductIds\": []}");
                }

                var payload = new
                {
                    contents = new[]
                    {
                        new
                        {
                            parts = new[]
                            {
                                new { text = promptBuilder.ToString() }
                            }
                        }
                    },
                    generationConfig = new
                    {
                        responseMimeType = "application/json"
                    }
                };

                var url = $"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={apiKey}";
                using var content = new StringContent(JsonSerializer.Serialize(payload), Encoding.UTF8, "application/json");

                using var response = await _httpClient.PostAsync(url, content, cancellationToken);
                if (response.IsSuccessStatusCode)
                {
                    var jsonStr = await response.Content.ReadAsStringAsync(cancellationToken);
                    using var doc = JsonDocument.Parse(jsonStr);
                    var text = ReadGeminiText(doc.RootElement);

                    if (!string.IsNullOrWhiteSpace(text))
                    {
                        var (advice, pickedIds) = ParseOutfitGeminiResponse(text);
                        if (!string.IsNullOrWhiteSpace(advice))
                        {
                            var pickedProducts = pickedIds
                                .Distinct()
                                .Where(candidateById.ContainsKey)
                                .Take(3)
                                .Select(id => ToRecommendedDto(candidateById[id]))
                                .ToList();

                            if (pickedProducts.Count == 0 && candidates.Count > 0)
                            {
                                pickedProducts = BuildFallbackPicks(candidates, product, 3);
                            }

                            var result = new OutfitRecommendationResponseDto(
                                $"[AI Fashion Stylist]: {advice.Trim()}",
                                IsFallback: false,
                                RecommendedProducts: pickedProducts);
                            _cache?.Set(cacheKey, result, TimeSpan.FromHours(6));
                            return result;
                        }
                    }
                }
                else
                {
                    _logger?.LogWarning("Gemini API call failed with status: {StatusCode}", response.StatusCode);
                }
            }
            catch (Exception ex) when (!cancellationToken.IsCancellationRequested)
            {
                _logger?.LogError(ex, "Lỗi khi gọi Google Gemini API.");
            }
        }

        cancellationToken.ThrowIfCancellationRequested();
        var defaultPicks = BuildFallbackPicks(candidates, product, 3);
        string fallback;
        if (product != null)
        {
            if (defaultPicks.Count > 0)
            {
                var names = string.Join(", ", defaultPicks.Select(p => $"'{p.Name}'"));
                fallback = $"[AI Fashion Stylist]: Đối với sản phẩm '{product.Name}' mang phong cách {product.CollectionName ?? "Luxury"}, bạn có thể phối hoàn chỉnh cùng {names} hiện có sẵn trên sàn để tạo tổng thể hài hòa và sang trọng.";
            }
            else
            {
                fallback = $"[AI Fashion Stylist]: Đối với sản phẩm '{product.Name}' mang phong cách {product.CollectionName ?? "Luxury"}, bạn nên phối cùng quần nỉ ống rộng dáng suông màu tối và áo khoác bomber hoặc jacket denim oversize. Hoàn thiện set đồ với kính mát gọng chữ nhật Double G để tăng nét thanh lịch, thượng lưu.";
            }
        }
        else
        {
            fallback = "[AI Fashion Stylist]: Xu hướng phối đồ thời thượng hiện nay là phong cách High-Low kết hợp giữa giày sneaker biểu tượng (Adidas Samba OG hoặc Gucci Ace) cùng áo nỉ form rộng và phụ kiện kính râm tối giản.";
        }

        var resultFallback = new OutfitRecommendationResponseDto(
            fallback,
            IsFallback: true,
            RecommendedProducts: defaultPicks);
        _cache?.Set(cacheKey, resultFallback, TimeSpan.FromHours(1));
        return resultFallback;
    }

    private static (string? Advice, List<int> Ids) ParseOutfitGeminiResponse(string rawText)
    {
        var cleaned = rawText.Trim();
        if (cleaned.StartsWith("```json", StringComparison.OrdinalIgnoreCase))
            cleaned = cleaned.Substring(7);
        else if (cleaned.StartsWith("```"))
            cleaned = cleaned.Substring(3);
        if (cleaned.EndsWith("```"))
            cleaned = cleaned.Substring(0, cleaned.Length - 3);
        cleaned = cleaned.Trim();

        if (cleaned.StartsWith("{"))
        {
            try
            {
                var parsed = JsonSerializer.Deserialize<GeminiOutfitPayload>(cleaned, new JsonSerializerOptions
                {
                    PropertyNameCaseInsensitive = true
                });
                if (parsed != null && !string.IsNullOrWhiteSpace(parsed.Advice))
                {
                    return (parsed.Advice.Trim(), parsed.RecommendedProductIds ?? new List<int>());
                }
            }
            catch
            {
                // Rơi xuống xử lý như văn bản thuần bên dưới nếu JSON không hợp lệ
            }
        }

        return (cleaned, new List<int>());
    }

    private async Task<List<CandidateProductRow>> SelectOutfitCandidatesAsync(
        Product? currentProduct,
        string normalizedQuery,
        CancellationToken cancellationToken)
    {
        var repo = _unitOfWork?.Products;
        if (repo == null)
        {
            return new List<CandidateProductRow>();
        }

        var excludedId = currentProduct?.Id ?? 0;
        var excludedCategory = currentProduct?.CategoryId > 0 ? currentProduct.CategoryId : (int?)null;

        List<CandidateProductRow> rows;
        var queryable = repo.Query();
        if (queryable is IAsyncEnumerable<Product>)
        {
            rows = await queryable
                .AsNoTracking()
                .Where(p => p.IsActive && p.StockQuantity > 0 && p.Id != excludedId && (!excludedCategory.HasValue || p.CategoryId != excludedCategory.Value))
                .Select(p => new CandidateProductRow(
                    p.Id,
                    p.SellerId,
                    p.CategoryId,
                    p.Category != null ? p.Category.Name : null,
                    p.Name,
                    p.CollectionName,
                    p.BasePrice,
                    p.ImageUrl,
                    p.Rating))
                .ToListAsync(cancellationToken);
        }
        else if (queryable != null)
        {
            rows = queryable
                .Where(p => p.IsActive && p.StockQuantity > 0 && p.Id != excludedId && (!excludedCategory.HasValue || p.CategoryId != excludedCategory.Value))
                .Select(p => new CandidateProductRow(
                    p.Id,
                    p.SellerId,
                    p.CategoryId,
                    p.Category != null ? p.Category.Name : null,
                    p.Name,
                    p.CollectionName,
                    p.BasePrice,
                    p.ImageUrl,
                    p.Rating))
                .ToList();
        }
        else
        {
            var all = await repo.GetAllAsync();
            if (all == null || all.Count == 0)
            {
                return new List<CandidateProductRow>();
            }

            rows = all
                .Where(p => p.IsActive && p.StockQuantity > 0 && p.Id != excludedId && (!excludedCategory.HasValue || p.CategoryId != excludedCategory.Value))
                .Select(p => new CandidateProductRow(
                    p.Id,
                    p.SellerId,
                    p.CategoryId,
                    p.Category != null ? p.Category.Name : null,
                    p.Name,
                    p.CollectionName,
                    p.BasePrice,
                    p.ImageUrl,
                    p.Rating))
                .ToList();
        }

        if (rows.Count == 0)
        {
            return new List<CandidateProductRow>();
        }

        var seed = ComputeDeterministicSeed($"{excludedId}:{normalizedQuery}");
        var selected = new List<CandidateProductRow>();
        const int maxPerCategory = 5;

        foreach (var catGroup in rows.GroupBy(r => r.CategoryId).OrderBy(g => g.Key))
        {
            var catPicked = new List<CandidateProductRow>();

            if (currentProduct != null)
            {
                var sameBrand = catGroup
                    .Where(r =>
                        (currentProduct.SellerId > 0 && r.SellerId == currentProduct.SellerId) ||
                        (!string.IsNullOrWhiteSpace(currentProduct.CollectionName) &&
                         string.Equals(r.CollectionName, currentProduct.CollectionName, StringComparison.OrdinalIgnoreCase)))
                    .OrderBy(r => Math.Abs(r.BasePrice - currentProduct.BasePrice))
                    .ThenByDescending(r => r.Rating)
                    .FirstOrDefault();

                if (sameBrand != null)
                {
                    catPicked.Add(sameBrand);
                }
            }

            var pickedIds = new HashSet<int>(catPicked.Select(p => p.Id));
            var byBrand = catGroup
                .Where(r => !pickedIds.Contains(r.Id))
                .GroupBy(r => r.SellerId > 0 ? $"s:{r.SellerId}" : $"n:{ExtractBrandPrefix(r.Name)}")
                .Select(g =>
                {
                    var items = g.OrderByDescending(x => x.Rating).ThenBy(x => x.Id).ToList();
                    return items[seed % items.Count];
                })
                .OrderBy(r => r.BasePrice)
                .ThenBy(r => r.Id)
                .ToList();

            var remainingSlots = maxPerCategory - catPicked.Count;
            if (byBrand.Count <= remainingSlots)
            {
                catPicked.AddRange(byBrand);
            }
            else
            {
                var offset = seed % byBrand.Count;
                for (var i = 0; i < remainingSlots; i++)
                {
                    var idx = (offset + (i * byBrand.Count) / remainingSlots) % byBrand.Count;
                    var candidate = byBrand[idx];
                    if (pickedIds.Add(candidate.Id))
                    {
                        catPicked.Add(candidate);
                    }
                }
            }

            selected.AddRange(catPicked);
        }

        return selected;
    }

    private static List<OutfitRecommendedProductDto> BuildFallbackPicks(
        List<CandidateProductRow> candidates,
        Product? currentProduct,
        int maxCount)
    {
        if (candidates.Count == 0 || maxCount <= 0)
        {
            return new List<OutfitRecommendedProductDto>();
        }

        var usedCategories = new HashSet<int>();
        if (currentProduct != null && currentProduct.CategoryId > 0)
        {
            usedCategories.Add(currentProduct.CategoryId);
        }

        var ranked = candidates
            .OrderByDescending(c =>
                currentProduct != null &&
                ((currentProduct.SellerId > 0 && c.SellerId == currentProduct.SellerId) ||
                 (!string.IsNullOrWhiteSpace(currentProduct.CollectionName) &&
                  string.Equals(c.CollectionName, currentProduct.CollectionName, StringComparison.OrdinalIgnoreCase)))
                    ? 1
                    : 0)
            .ThenBy(c => currentProduct != null && currentProduct.BasePrice > 0
                ? Math.Abs(c.BasePrice - currentProduct.BasePrice)
                : c.BasePrice)
            .ThenByDescending(c => c.Rating);

        var picks = new List<OutfitRecommendedProductDto>();
        foreach (var item in ranked)
        {
            if (!usedCategories.Add(item.CategoryId))
            {
                continue;
            }
            picks.Add(ToRecommendedDto(item));
            if (picks.Count >= maxCount)
            {
                break;
            }
        }

        return picks;
    }

    private static OutfitRecommendedProductDto ToRecommendedDto(CandidateProductRow row) =>
        new(row.Id, row.Name, row.BasePrice, row.ImageUrl, row.CategoryId, row.CategoryName, row.CollectionName);

    private static string ExtractBrandPrefix(string name)
    {
        var idx = name.IndexOf(" - ", StringComparison.Ordinal);
        return idx > 0 ? name.Substring(0, idx).Trim().ToLowerInvariant() : name.Trim().ToLowerInvariant();
    }

    private static int ComputeDeterministicSeed(string text)
    {
        unchecked
        {
            uint hash = 2166136261;
            foreach (var ch in text)
            {
                hash ^= ch;
                hash *= 16777619;
            }
            return (int)(hash & 0x7FFFFFFF);
        }
    }

    public async Task<GeneratedProductDescriptionResponseDto> GenerateProductDescriptionAsync(GenerateProductDescriptionRequestDto request, CancellationToken cancellationToken = default)
    {
        cancellationToken.ThrowIfCancellationRequested();
        var cacheKey = "ai_desc_" + JsonSerializer.Serialize(new
        {
            ProductName = request.ProductName.Trim(),
            Brand = request.Brand?.Trim(),
            CategoryName = request.CategoryName?.Trim(),
            Keywords = request.Keywords?.Trim(),
            Material = request.Material?.Trim(),
            CareInstructions = request.CareInstructions?.Trim()
        });
        if (_cache != null && _cache.TryGetValue(cacheKey, out GeneratedProductDescriptionResponseDto? cached) && cached != null)
        {
            _logger?.LogInformation("Hit AI Cache cho mô tả sản phẩm '{Key}'", cacheKey);
            return cached;
        }

        var apiKey = Environment.GetEnvironmentVariable("GEMINI_API_KEY")
                     ?? _configuration?["Gemini:ApiKey"];
        var model = _configuration?["Gemini:Model"] ?? "gemini-3-flash-preview";

        if (!string.IsNullOrWhiteSpace(apiKey))
        {
            try
            {
                var promptBuilder = new StringBuilder();
                promptBuilder.AppendLine("Bạn là chuyên gia cố vấn sáng tạo nội dung và phong cách thời trang xa xỉ của sàn thương mại điện tử Aethelgard Shopping Mall.");
                promptBuilder.AppendLine("Nhiệm vụ: Hãy tạo thông tin mô tả chi tiết cho sản phẩm mới đăng bán của người bán (Seller).");
                promptBuilder.AppendLine($"- Tên sản phẩm: {request.ProductName}");
                if (!string.IsNullOrEmpty(request.CategoryName)) promptBuilder.AppendLine($"- Danh mục: {request.CategoryName}");
                if (!string.IsNullOrEmpty(request.Brand)) promptBuilder.AppendLine($"- Thương hiệu / BST: {request.Brand}");
                if (!string.IsNullOrEmpty(request.Keywords)) promptBuilder.AppendLine($"- Điểm nổi bật / Từ khóa: {request.Keywords}");
                if (!string.IsNullOrWhiteSpace(request.Material)) promptBuilder.AppendLine($"- Chất liệu xác nhận: {request.Material}");
                if (!string.IsNullOrWhiteSpace(request.CareInstructions)) promptBuilder.AppendLine($"- Cách bảo quản xác nhận: {request.CareInstructions}");
                promptBuilder.AppendLine("Không suy đoán chất liệu hoặc cách bảo quản. Nếu chưa có thông tin, trả chuỗi rỗng cho trường tương ứng.");
                promptBuilder.AppendLine("YÊU CẦU: Hãy trả về DUY NHẤT một chuỗi JSON hợp lệ không kèm bất kỳ thẻ markdown fence ```json nào, định dạng như sau:");
                promptBuilder.AppendLine("{");
                promptBuilder.AppendLine("  \"seoTitle\": \"Tiêu đề sản phẩm chuẩn SEO sang trọng dưới 70 ký tự\",");
                promptBuilder.AppendLine("  \"description\": \"Đoạn văn mô tả thời trang lôi cuốn, nêu bật phom dáng, chất liệu và phong thái đẳng cấp (từ 2-3 đoạn văn tinh tế)\",");
                promptBuilder.AppendLine("  \"material\": \"Chất liệu đã xác nhận, hoặc chuỗi rỗng\",");
                promptBuilder.AppendLine("  \"careInstructions\": \"Hướng dẫn đã xác nhận, hoặc chuỗi rỗng\"");
                promptBuilder.AppendLine("}");

                var payload = new
                {
                    contents = new[]
                    {
                        new
                        {
                            parts = new[]
                            {
                                new { text = promptBuilder.ToString() }
                            }
                        }
                    }
                };

                var url = $"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={apiKey}";
                using var content = new StringContent(JsonSerializer.Serialize(payload), Encoding.UTF8, "application/json");

                using var response = await _httpClient.PostAsync(url, content, cancellationToken);
                if (response.IsSuccessStatusCode)
                {
                    var jsonStr = await response.Content.ReadAsStringAsync(cancellationToken);
                    using var doc = JsonDocument.Parse(jsonStr);
                    var text = ReadGeminiText(doc.RootElement);

                    if (!string.IsNullOrWhiteSpace(text))
                    {
                        var cleanedJson = text.Trim();
                        if (cleanedJson.StartsWith("```json", StringComparison.OrdinalIgnoreCase))
                        {
                            cleanedJson = cleanedJson.Substring(7);
                        }
                        if (cleanedJson.StartsWith("```"))
                        {
                            cleanedJson = cleanedJson.Substring(3);
                        }
                        if (cleanedJson.EndsWith("```"))
                        {
                            cleanedJson = cleanedJson.Substring(0, cleanedJson.Length - 3);
                        }
                        cleanedJson = cleanedJson.Trim();

                        var parsed = JsonSerializer.Deserialize<GeneratedProductDescriptionResponseDto>(cleanedJson, new JsonSerializerOptions
                        {
                            PropertyNameCaseInsensitive = true
                        });

                        if (parsed != null && !string.IsNullOrWhiteSpace(parsed.Description))
                        {
                            parsed.IsFallback = false;
                            _cache?.Set(cacheKey, parsed, TimeSpan.FromHours(12));
                            return parsed;
                        }
                    }
                }
            }
            catch (Exception ex) when (!cancellationToken.IsCancellationRequested)
            {
                _logger?.LogError(ex, "Lỗi khi gọi Gemini sinh mô tả sản phẩm.");
            }
        }

        cancellationToken.ThrowIfCancellationRequested();
        // Fallback sang mẫu mô tả cao cấp nếu API bận
        var name = request.ProductName.Trim();
        var brand = request.Brand?.Trim();
        var category = request.CategoryName?.Trim();
        var facts = new List<string> { $"Sản phẩm: {name}." };
        if (!string.IsNullOrWhiteSpace(brand)) facts.Add($"Thương hiệu: {brand}.");
        if (!string.IsNullOrWhiteSpace(category)) facts.Add($"Danh mục: {category}.");
        var fallbackDto = new GeneratedProductDescriptionResponseDto
        {
            IsFallback = true,
            SeoTitle = string.IsNullOrWhiteSpace(brand) ? name : $"{name} — {brand}",
            Description = string.Join(" ", facts),
            Material = request.Material?.Trim() ?? string.Empty,
            CareInstructions = request.CareInstructions?.Trim() ?? string.Empty
        };

        _cache?.Set(cacheKey, fallbackDto, TimeSpan.FromHours(2));
        return fallbackDto;
    }

    private static string? ReadGeminiText(JsonElement root)
    {
        if (root.ValueKind != JsonValueKind.Object ||
            !root.TryGetProperty("candidates", out var candidates) || candidates.ValueKind != JsonValueKind.Array)
        {
            return null;
        }

        foreach (var candidate in candidates.EnumerateArray())
        {
            if (candidate.ValueKind != JsonValueKind.Object ||
                !candidate.TryGetProperty("content", out var content) || content.ValueKind != JsonValueKind.Object ||
                !content.TryGetProperty("parts", out var parts) || parts.ValueKind != JsonValueKind.Array)
            {
                continue;
            }

            var text = new StringBuilder();
            foreach (var part in parts.EnumerateArray())
            {
                if (part.ValueKind == JsonValueKind.Object && part.TryGetProperty("text", out var value) &&
                    value.ValueKind == JsonValueKind.String)
                {
                    text.Append(value.GetString());
                }
            }

            if (!string.IsNullOrWhiteSpace(text.ToString()))
            {
                return text.ToString();
            }
        }

        return null;
    }
}
