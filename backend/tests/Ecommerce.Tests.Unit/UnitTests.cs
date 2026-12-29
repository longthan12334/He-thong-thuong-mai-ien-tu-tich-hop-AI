using AutoMapper;
using Ecommerce.BLL.Interfaces;
using Ecommerce.BLL.Mappings;
using Ecommerce.BLL.Services;
using Ecommerce.Common.DTOs;
using Ecommerce.Common.Entities;
using Ecommerce.Common.Enums;
using Ecommerce.Common.Exceptions;
using Ecommerce.DAL.Interfaces;
using Microsoft.Extensions.Configuration;
using Moq;
using Xunit;

namespace Ecommerce.Tests.Unit;

public class ServiceUnitTests
{
    private readonly IMapper _mapper;

    public ServiceUnitTests()
    {
        var config = new MapperConfiguration(cfg => cfg.AddProfile<MappingProfile>());
        _mapper = config.CreateMapper();
    }

    [Fact]
    public async Task GetInventorySummary_CalculatesCorrectly()
    {
        // Arrange
        var mockUow = new Mock<IUnitOfWork>();
        var products = new List<Product>
        {
            new() { Id = 1, Name = "Giày Samba", Sku = "SKU1", BasePrice = 1000000m, StockQuantity = 20, StockStatus = StockStatus.InStock, IsActive = true },
            new() { Id = 2, Name = "Áo Khoác", Sku = "SKU2", BasePrice = 2000000m, StockQuantity = 5, StockStatus = StockStatus.LowStock, IsActive = true }
        };

        var mockRepo = new Mock<IGenericRepository<Product>>();
        mockRepo.Setup(r => r.GetAllAsync()).ReturnsAsync(products);
        mockUow.Setup(u => u.Products).Returns(mockRepo.Object);

        var inventoryService = new InventoryService(mockUow.Object);

        // Act
        var result = await inventoryService.GetInventorySummaryAsync();

        // Assert
        Assert.Equal(2, result.TotalSku);
        Assert.Equal(25, result.TotalStockItems);
        Assert.Equal(30000000m, result.TotalStockValue);
        Assert.Equal(1, result.LowStockAlertCount);
    }

    [Fact]
    public async Task RestockProduct_IncreasesQuantity()
    {
        // Arrange
        var mockUow = new Mock<IUnitOfWork>();
        var product = new Product { Id = 10, StockQuantity = 5, StockStatus = StockStatus.LowStock };

        mockUow.Setup(u => u.Products.GetByIdAsync(10)).ReturnsAsync(product);
        mockUow.Setup(u => u.SaveChangesAsync(default)).ReturnsAsync(1);

        var inventoryService = new InventoryService(mockUow.Object);

        // Act
        var success = await inventoryService.RestockProductAsync(new RestockRequestDto { ProductId = 10, AdditionalQuantity = 20 });

        // Assert
        Assert.True(success);
        Assert.Equal(25, product.StockQuantity);
        Assert.Equal(StockStatus.InStock, product.StockStatus);
    }

    [Fact]
    public async Task AIStylist_GeneratesRecommendation()
    {
        // Arrange
        var mockUow = new Mock<IUnitOfWork>();
        var product = new Product { Id = 101, Name = "Giày Adidas Samba OG", CollectionName = "Adidas Terrace" };
        mockUow.Setup(u => u.Products.GetByIdAsync(101)).ReturnsAsync(product);

        var aiService = new AIService(mockUow.Object);

        // Act
        var result = await aiService.GenerateOutfitRecommendationAsync("phối đồ thế nào", 101);

        // Assert
        Assert.NotNull(result);
        Assert.True(result.IsFallback);
        Assert.Contains("AI Fashion Stylist", result.Recommendation);
        Assert.Contains("Adidas Samba OG", result.Recommendation);
    }

    [Fact]
    public async Task LoginAsync_ThrowsUnauthorized_WhenAccountIsLocked()
    {
        // Arrange
        var mockUow = new Mock<IUnitOfWork>();
        var lockedUser = new User
        {
            Id = 99,
            Email = "locked@aethelgard.com",
            PasswordHash = AuthService.HashPassword("Password123!"),
            Role = UserRole.Customer,
            IsActive = false,
        };
        var mockUserRepo = new Mock<IGenericRepository<User>>();
        mockUserRepo
            .Setup(r => r.FindAsync(It.IsAny<System.Linq.Expressions.Expression<Func<User, bool>>>()))
            .ReturnsAsync(new List<User> { lockedUser });
        mockUow.Setup(u => u.Users).Returns(mockUserRepo.Object);

        var config = new Mock<IConfiguration>().Object;

        var authService = new AuthService(mockUow.Object, config);

        // Act & Assert
        var ex = await Assert.ThrowsAsync<UnauthorizedException>(() =>
            authService.LoginAsync(new LoginRequestDto { Email = "locked@aethelgard.com", Password = "Password123!" }));
        Assert.Contains("khóa", ex.Message);
    }

    [Fact]
    public async Task GoogleLoginAsync_ThrowsBadRequest_WhenCredentialEmpty()
    {
        var mockUow = new Mock<IUnitOfWork>();
        var config = new Mock<IConfiguration>().Object;
        var authService = new AuthService(mockUow.Object, config);

        await Assert.ThrowsAsync<BadRequestException>(() =>
            authService.GoogleLoginAsync(new GoogleLoginRequestDto { Credential = "" }));
    }

    [Fact]
    public async Task AIStylist_AttachesGroundedProductsFromGeminiJson_AndFiltersUnknownIds()
    {
        var mainProduct = new Product
        {
            Id = 10,
            SellerId = 1,
            CategoryId = 1,
            Name = "Gucci - Ace Embroidered Sneaker",
            CollectionName = "Gucci Official Collection",
            BasePrice = 18000000m,
            StockQuantity = 5,
            IsActive = true
        };
        var jacket = new Product
        {
            Id = 20,
            SellerId = 2,
            CategoryId = 2,
            Category = new Category { Id = 2, Name = "Trang Phục & Quần Áo" },
            Name = "Saint Laurent - Wool Tailored Blazer",
            BasePrice = 42000000m,
            ImageUrl = "/img/blazer.jpg",
            StockQuantity = 3,
            IsActive = true
        };
        var bag = new Product
        {
            Id = 30,
            SellerId = 3,
            CategoryId = 3,
            Category = new Category { Id = 3, Name = "Túi Xách & Balo" },
            Name = "Bottega Veneta - Cassette Crossbody Bag",
            BasePrice = 35000000m,
            ImageUrl = "/img/bag.jpg",
            StockQuantity = 4,
            IsActive = true
        };

        var allProducts = new List<Product> { mainProduct, jacket, bag };
        var mockRepo = new Mock<IGenericRepository<Product>>();
        mockRepo.Setup(r => r.GetByIdAsync(10)).ReturnsAsync(mainProduct);
        mockRepo.Setup(r => r.Query()).Returns(allProducts.AsQueryable());

        var mockUow = new Mock<IUnitOfWork>();
        mockUow.Setup(u => u.Products).Returns(mockRepo.Object);

        var mockConfig = new Mock<IConfiguration>();
        mockConfig.Setup(c => c["Gemini:ApiKey"]).Returns("fake-test-key");
        mockConfig.Setup(c => c["Gemini:Model"]).Returns("gemini-3-flash-preview");

        const string geminiResponseJson = """
        {
          "candidates": [
            {
              "content": {
                "parts": [
                  {
                    "text": "{\"advice\":\"Phối Gucci Ace cùng áo blazer Saint Laurent và túi Bottega Veneta tạo phong thái thanh lịch.\",\"recommendedProductIds\":[20,99999,30]}"
                  }
                ]
              }
            }
          ]
        }
        """;

        using var httpClient = new HttpClient(new StubHttpMessageHandler(geminiResponseJson));
        var aiService = new AIService(mockUow.Object, mockConfig.Object, httpClient: httpClient);

        var result = await aiService.GenerateOutfitRecommendationAsync("Đi tiệc tối sang trọng", 10);

        Assert.NotNull(result);
        Assert.False(result.IsFallback);
        Assert.Contains("Saint Laurent", result.Recommendation);
        Assert.NotNull(result.RecommendedProducts);
        Assert.Equal(new[] { 20, 30 }, result.RecommendedProducts!.Select(p => p.Id).ToArray());
    }

    private sealed class StubHttpMessageHandler(string responseBody) : HttpMessageHandler
    {
        protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancellationToken) =>
            Task.FromResult(new HttpResponseMessage(System.Net.HttpStatusCode.OK)
            {
                Content = new StringContent(responseBody, System.Text.Encoding.UTF8, "application/json")
            });
    }
}
