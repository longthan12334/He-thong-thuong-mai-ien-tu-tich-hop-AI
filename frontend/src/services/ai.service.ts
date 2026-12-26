import apiClient from './api-client';

export interface AIRecommendedProduct {
  id: number;
  name: string;
  basePrice: number;
  imageUrl: string;
  categoryId: number;
  categoryName?: string | null;
  collectionName?: string | null;
}

const fallbackOutfit: {
  text: string;
  isFallback: boolean;
  recommendedProducts: AIRecommendedProduct[];
} = {
  text:
    'Phối theo nguyên tắc High-Low: một item điểm nhấn cao cấp kết hợp với trang phục tối giản tông trung tính, ' +
    'thêm một phụ kiện kim loại hoặc kính râm gọng mảnh để hoàn thiện tổng thể.',
  isFallback: true,
  recommendedProducts: [],
};

/**
 * AI Fashion Stylist — gọi endpoint Backend: GET /api/ai/recommend?query=&productId=
 * Khi Backend không phản hồi, trả về gợi ý dự phòng để giao diện khách không bị trống.
 */
export const aiService = {
  async getOutfitRecommendation(
    query: string,
    productId?: number,
    signal?: AbortSignal
  ): Promise<{ text: string; isFallback: boolean; recommendedProducts: AIRecommendedProduct[] }> {
    try {
      const res = await apiClient.get('/ai/recommend', { params: { query, productId }, signal, timeout: 30000 });
      const raw: unknown = res.data?.recommendation;
      const rawProducts: unknown = res.data?.recommendedProducts;
      const recommendedProducts: AIRecommendedProduct[] = Array.isArray(rawProducts)
        ? rawProducts
            .filter(
              (item): item is Record<string, unknown> =>
                Boolean(item) &&
                typeof item === 'object' &&
                typeof (item as Record<string, unknown>).id === 'number' &&
                typeof (item as Record<string, unknown>).name === 'string'
            )
            .map((item) => ({
              id: item.id as number,
              name: item.name as string,
              basePrice: typeof item.basePrice === 'number' ? item.basePrice : 0,
              imageUrl: typeof item.imageUrl === 'string' ? item.imageUrl : '',
              categoryId: typeof item.categoryId === 'number' ? item.categoryId : 0,
              categoryName: typeof item.categoryName === 'string' ? item.categoryName : undefined,
              collectionName: typeof item.collectionName === 'string' ? item.collectionName : undefined,
            }))
        : [];

      if (typeof raw === 'string') {
        const text = raw.replace(/^\[AI Fashion Stylist\]:\s*/i, '').trim();
        if (text) {
          return {
            text,
            isFallback: res.data?.isFallback === true,
            recommendedProducts,
          };
        }
      }
      return fallbackOutfit;
    } catch {
      return fallbackOutfit;
    }
  },

  async generateProductDescription(data: {
    productName: string;
    categoryName?: string;
    brand?: string;
    keywords?: string;
    material?: string;
    careInstructions?: string;
  }, signal?: AbortSignal): Promise<{
    seoTitle: string;
    description: string;
    material: string;
    careInstructions: string;
    isFallback?: boolean;
  }> {
    try {
      const res = await apiClient.post('/ai/generate-description', data, { signal, timeout: 30000 });
      return res.data;
    } catch {
      const name = data.productName.trim();
      const brand = data.brand?.trim();
      const category = data.categoryName?.trim();
      return {
        isFallback: true,
        seoTitle: brand ? `${name} — ${brand}` : name,
        description: [
          `Sản phẩm: ${name}.`,
          brand && `Thương hiệu: ${brand}.`,
          category && `Danh mục: ${category}.`,
        ].filter(Boolean).join(' '),
        material: data.material?.trim() ?? '',
        careInstructions: data.careInstructions?.trim() ?? '',
      };
    }
  },
};
