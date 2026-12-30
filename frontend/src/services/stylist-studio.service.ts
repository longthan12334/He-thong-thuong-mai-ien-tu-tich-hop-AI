/**
 * Service giao tiếp với Aethelgard AI Stylist Sidecar (http://localhost:8000).
 * Cấu hình endpoint qua biến môi trường NEXT_PUBLIC_AI_STYLIST_URL.
 * Không lộ thông tin mô hình hay khóa nội bộ lên giao diện khách hàng.
 */

export const AI_STYLIST_BASE_URL = (
  process.env.NEXT_PUBLIC_AI_STYLIST_URL || 'http://localhost:8000'
).replace(/\/+$/, '');

export const MAINTENANCE_TEXT = 'Hệ thống đang bảo trì, vui lòng quay lại sau.';

export interface StylistProfile {
  gender: '' | 'F' | 'M';
  height_cm: number | null;
  weight_kg: number | null;
  fit_pref: '' | 'slim' | 'regular' | 'relaxed';
  styles: string[];
  budget_tier: '' | 'under10' | '10to25' | 'over25';
}

export interface StylistOptionEntry {
  value: string;
  stock: number;
}

export interface StylistProductOptions {
  colors: StylistOptionEntry[];
  sizes: StylistOptionEntry[];
  default_color?: string;
  default_size?: string;
  has_variants?: boolean;
}

export interface StylistItem {
  id: number;
  name: string;
  brand?: string;
  categoryId: number;
  categoryName?: string | null;
  gender?: string;
  basePrice: number;
  imageUrl: string;
  stockQuantity?: number;
  description?: string;
  matchReason?: string;
  options?: StylistProductOptions;
}

export interface StarterResponse {
  anchor: StylistItem | null;
  sectionLabel: string;
  picks: StylistItem[];
  hiddenMore: number;
  suggestedSize?: { size: string; note: string } | null;
}

export interface ChatResponse {
  sessionId: string;
  advice: string;
  isMaintenance: boolean;
  picks: StylistItem[];
  constraints: Record<string, unknown>;
  level2Online: boolean;
  latencyMs?: number;
}

export interface SwapResponse {
  found: boolean;
  item: StylistItem | null;
}

export interface StatusResponse {
  level2Online: boolean;
  status: string;
  summary: string;
}

export const EMPTY_STYLIST_PROFILE: StylistProfile = {
  gender: '',
  height_cm: null,
  weight_kg: null,
  fit_pref: '',
  styles: [],
  budget_tier: '',
};

async function requestJson<T>(
  path: string,
  options?: { method?: 'GET' | 'POST'; body?: unknown; signal?: AbortSignal; timeoutMs?: number }
): Promise<T> {
  const timeoutMs = options?.timeoutMs ?? 20000;
  const controller = new AbortController();
  const onParentAbort = () => controller.abort();
  if (options?.signal) {
    if (options.signal.aborted) controller.abort();
    else options.signal.addEventListener('abort', onParentAbort, { once: true });
  }
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const res = await fetch(`${AI_STYLIST_BASE_URL}${path}`, {
      method: options?.method ?? 'GET',
      headers: options?.body !== undefined ? { 'Content-Type': 'application/json' } : undefined,
      body: options?.body !== undefined ? JSON.stringify(options.body) : undefined,
      signal: controller.signal,
    });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    return (await res.json()) as T;
  } finally {
    clearTimeout(timer);
    if (options?.signal) options.signal.removeEventListener('abort', onParentAbort);
  }
}

export const stylistStudioService = {
  async getStatus(signal?: AbortSignal): Promise<StatusResponse> {
    try {
      return await requestJson<StatusResponse>('/api/ai/status', { signal, timeoutMs: 4500 });
    } catch {
      return { level2Online: false, status: 'offline', summary: '' };
    }
  },

  async getStarter(
    anchorId: number,
    profile?: StylistProfile,
    expandAll = false,
    signal?: AbortSignal
  ): Promise<StarterResponse> {
    return requestJson<StarterResponse>('/api/ai/starter', {
      method: 'POST',
      body: { anchorId, profile: profile ?? null, expandAll },
      signal,
      timeoutMs: 12000,
    });
  },

  async getProductDetail(productId: number, signal?: AbortSignal): Promise<StylistItem> {
    return requestJson<StylistItem>(`/api/ai/product/${productId}`, { signal, timeoutMs: 8000 });
  },

  async chat(
    payload: { sessionId: string; query: string; anchorId: number; profile?: StylistProfile },
    signal?: AbortSignal
  ): Promise<ChatResponse> {
    return requestJson<ChatResponse>('/api/ai/chat', {
      method: 'POST',
      body: payload,
      signal,
      timeoutMs: 45000,
    });
  },

  async swapItem(
    payload: {
      anchorId: number;
      oldProductId: number;
      excludeIds: number[];
      profile?: StylistProfile;
      maxPrice?: number | null;
    },
    signal?: AbortSignal
  ): Promise<SwapResponse> {
    return requestJson<SwapResponse>('/api/ai/swap', {
      method: 'POST',
      body: payload,
      signal,
      timeoutMs: 10000,
    });
  },
};
