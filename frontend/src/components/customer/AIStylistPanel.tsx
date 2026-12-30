'use client';

import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import Link from 'next/link';
import type { Product } from '@/types';
import { useAuth } from '@/hooks/useAuth';
import { useCart } from '@/hooks/useCart';
import { useToast } from '@/hooks/useToast';
import { formatVND } from '@/lib/utils';
import { FALLBACK_IMAGE } from '@/lib/constants';
import { buildSpecs, extractBrand, getProductOptions } from '@/lib/customer';
import {
  EMPTY_STYLIST_PROFILE,
  MAINTENANCE_TEXT,
  stylistStudioService,
  type StylistItem,
  type StylistProductOptions,
  type StylistProfile,
} from '@/services/stylist-studio.service';
import '@/styles/ai-stylist-panel.css';

interface AIStylistPanelProps {
  product: Pick<Product, 'id' | 'name' | 'categoryId' | 'basePrice'> & Partial<Product>;
  catalog: Product[];
}

interface OutfitEntry extends StylistItem {
  size: string;
  color: string;
}

interface ChatTurn {
  query: string;
  advice: string;
  picks: StylistItem[];
  isMaintenance: boolean;
}

interface PickerState {
  mode: 'anchor' | 'outfit' | 'cart';
  item: StylistItem;
  size: string;
  color: string;
}

interface DetailState extends StylistItem {
  selSize: string;
  selColor: string;
}

const PROFILE_KEY = 'aethelgard_style_profile_v1';

const CHIPS_FIRST = [
  'Đi làm văn phòng thanh lịch',
  'Dạo phố cuối tuần năng động',
  'Dự tiệc cưới ngoài trời',
  'Hẹn hò buổi tối',
];

const CHIPS_NEXT = [
  'Giảm ngân sách mỗi món dưới 15 triệu',
  'Kiểm tra các món vừa gợi ý còn size M không?',
  'Đổi sang phong cách tối giản hơn',
  'Thêm phụ kiện tạo điểm nhấn',
];

const SLOTS: Array<[number, string, string]> = [
  [1, 'Giày dép', 'Gợi ý thêm giày dép phù hợp với set đồ hiện tại.'],
  [2, 'Trang phục', 'Gợi ý thêm trang phục phù hợp với set đồ hiện tại.'],
  [3, 'Túi xách', 'Gợi ý thêm túi xách phối cùng set đồ hiện tại.'],
  [4, 'Kính mát', 'Gợi ý thêm kính mát phối cùng set đồ hiện tại.'],
  [5, 'Phụ kiện', 'Gợi ý thêm phụ kiện tạo điểm nhấn cho set đồ hiện tại.'],
  [6, 'Trang sức', 'Gợi ý thêm trang sức tinh tế phối cùng set đồ hiện tại.'],
];

const STYLE_LABELS: Record<string, string> = {
  minimal: 'Tối giản',
  office: 'Công sở',
  street: 'Đường phố',
  classic: 'Cổ điển',
  evening: 'Tiệc tối',
};

const FIT_LABELS: Record<string, string> = {
  slim: 'Ôm gọn',
  regular: 'Vừa vặn',
  relaxed: 'Rộng thoải mái',
};

const BUDGET_LABELS: Record<string, string> = {
  '': 'Không giới hạn',
  under10: 'Dưới 10tr',
  '10to25': '10–25tr',
  over25: 'Trên 25tr',
};

const fmtVariant = (size?: string, color?: string) =>
  [color, size ? `Size ${size}` : ''].filter(Boolean).join(' · ') || 'Tiêu chuẩn';

const isProfileEmpty = (p: StylistProfile) =>
  !p.gender &&
  !p.height_cm &&
  !p.weight_kg &&
  !p.fit_pref &&
  !(p.styles || []).length &&
  !p.budget_tier;

function profileBadge(p: StylistProfile): string {
  if (isProfileEmpty(p)) return 'Cho tôi hiểu bạn hơn';
  const parts: string[] = [];
  if (p.gender === 'F') parts.push('Nữ');
  else if (p.gender === 'M') parts.push('Nam');
  if (p.height_cm) {
    parts.push(
      p.height_cm >= 100
        ? `${Math.floor(p.height_cm / 100)}m${String(p.height_cm % 100).padStart(2, '0')}`
        : `${p.height_cm}cm`
    );
  }
  if (p.weight_kg) parts.push(`${p.weight_kg}kg`);
  if (p.styles?.length) parts.push(STYLE_LABELS[p.styles[0]] || p.styles[0]);
  else if (p.fit_pref) parts.push(FIT_LABELS[p.fit_pref] || '');
  else if (p.budget_tier) parts.push(BUDGET_LABELS[p.budget_tier] || '');
  return parts.filter(Boolean).slice(0, 4).join(' · ') || 'Hồ sơ của bạn';
}

function estimateVnSize(
  p: StylistProfile,
  anchorGender?: string
): { size: string; note: string } | null {
  const h = p.height_cm ?? 0;
  const w = p.weight_kg ?? 0;
  const hOk = h >= 130 && h <= 215;
  const wOk = w >= 30 && w <= 160;
  if (!hOk && !wOk) return null;

  const g = p.gender === 'M' || p.gender === 'F' ? p.gender : anchorGender === 'M' ? 'M' : 'F';
  const hIdx =
    g === 'M'
      ? h < 167 ? 0 : h < 173 ? 1 : h < 179 ? 2 : 3
      : h < 156 ? 0 : h < 162 ? 1 : h < 168 ? 2 : 3;
  const wIdx =
    g === 'M'
      ? w < 58 ? 0 : w < 67 ? 1 : w < 76 ? 2 : 3
      : w < 48 ? 0 : w < 55 ? 1 : w < 62 ? 2 : 3;

  let idx = hOk && wOk ? Math.round(0.4 * hIdx + 0.6 * wIdx) : wOk ? wIdx : hIdx;
  const bmi = hOk && wOk ? w / Math.pow(h / 100, 2) : null;
  if (p.fit_pref === 'relaxed' && idx < 3) idx += 1;
  else if (p.fit_pref === 'slim' && idx > 0 && (bmi === null || bmi < 24.5)) idx -= 1;

  const size = ['S', 'M', 'L', 'XL'][Math.max(0, Math.min(3, idx))];
  let note = 'dễ phối nhiều phom dáng';
  if (bmi !== null && bmi >= 24) note = 'ưu tiên phom đứng dáng, gọn vai';
  else if ((g === 'M' && hOk && h < 168) || (g === 'F' && hOk && h < 160)) {
    note = 'ưu tiên phom gọn, tôn chiều cao';
  } else if ((g === 'M' && hOk && h >= 178) || (g === 'F' && hOk && h >= 169)) {
    note = 'hợp dáng dài, layering hoặc phom rộng';
  }
  return { size, note };
}

function readStoredProfile(): StylistProfile {
  try {
    const raw = localStorage.getItem(PROFILE_KEY);
    if (!raw) return { ...EMPTY_STYLIST_PROFILE };
    const parsed = JSON.parse(raw) as Partial<StylistProfile>;
    return {
      gender: parsed.gender === 'M' || parsed.gender === 'F' ? parsed.gender : '',
      height_cm: typeof parsed.height_cm === 'number' ? parsed.height_cm : null,
      weight_kg: typeof parsed.weight_kg === 'number' ? parsed.weight_kg : null,
      fit_pref:
        parsed.fit_pref === 'slim' || parsed.fit_pref === 'regular' || parsed.fit_pref === 'relaxed'
          ? parsed.fit_pref
          : '',
      styles: Array.isArray(parsed.styles) ? parsed.styles.filter((s) => typeof s === 'string') : [],
      budget_tier:
        parsed.budget_tier === 'under10' ||
        parsed.budget_tier === '10to25' ||
        parsed.budget_tier === 'over25'
          ? parsed.budget_tier
          : '',
    };
  } catch {
    return { ...EMPTY_STYLIST_PROFILE };
  }
}

function productToStylistOptions(p: Partial<Product>): StylistProductOptions {
  const opts = getProductOptions(p.variants);
  const colors = opts.colors.map((c) => ({ value: c.value, stock: c.stock }));
  const sizes = opts.sizes.map((s) => ({ value: s.value, stock: s.stock }));
  return {
    colors,
    sizes,
    default_color: colors.find((c) => c.stock > 0)?.value || colors[0]?.value || '',
    default_size: sizes.find((s) => s.stock > 0)?.value || sizes[0]?.value || '',
    has_variants: colors.length > 0 || sizes.length > 0,
  };
}

function pickLocalOptions(item: StylistItem, suggestedSize?: string | null): { size: string; color: string } {
  const opts = item.options;
  const inStockSizes = (opts?.sizes || []).filter((s) => s.stock > 0);
  const preferredSize =
    suggestedSize && inStockSizes.some((s) => s.value.toUpperCase() === suggestedSize.toUpperCase())
      ? inStockSizes.find((s) => s.value.toUpperCase() === suggestedSize.toUpperCase())?.value || ''
      : '';
  return {
    size: preferredSize || opts?.default_size || inStockSizes[0]?.value || '',
    color: opts?.default_color || (opts?.colors || []).find((c) => c.stock > 0)?.value || '',
  };
}

function newSessionId(productId: number): string {
  return `pdp-${productId}-${Math.random().toString(36).slice(2, 10)}`;
}

function buildLocalStarter(
  product: AIStylistPanelProps['product'],
  catalog: Product[]
): StylistItem[] {
  const brand = extractBrand(product as Product);
  const usedCats = new Set<number>([product.categoryId]);
  const ranked = catalog
    .filter((p) => p.id !== product.id && p.categoryId !== product.categoryId && (p.stockQuantity ?? 1) > 0)
    .map((p) => {
      let score = (p.rating || 0) / 5;
      if (brand && extractBrand(p) === brand) score += 1.5;
      if (product.basePrice > 0) {
        score += Math.max(0, 1 - Math.abs(p.basePrice - product.basePrice) / product.basePrice);
      }
      return { p, score };
    })
    .sort((a, b) => b.score - a.score);

  const picks: StylistItem[] = [];
  for (const { p } of ranked) {
    if (usedCats.has(p.categoryId)) continue;
    usedCats.add(p.categoryId);
    picks.push({
      id: p.id,
      name: p.name,
      brand: extractBrand(p) || undefined,
      categoryId: p.categoryId,
      categoryName: p.categoryName || 'Phối kèm',
      basePrice: p.basePrice,
      imageUrl: p.imageUrl || FALLBACK_IMAGE,
      stockQuantity: p.stockQuantity,
      description: p.description,
      matchReason: brand && extractBrand(p) === brand ? 'Cùng nhà mốt' : 'Phối màu hài hòa',
      options: productToStylistOptions(p),
    });
    if (picks.length === 3) break;
  }
  return picks;
}

export const AIStylistPanel: React.FC<AIStylistPanelProps> = ({ product, catalog }) => {
  const { user } = useAuth();
  const { cart, totalQty, addToCart, setIsCartOpen, setIsCheckoutOpen } = useCart();
  const { showToast } = useToast();
  const isManagement = user?.role === 'Seller' || user?.role === 'Admin';
  const blockManagement = useCallback(() => {
    if (!isManagement) return false;
    showToast('Chức năng giỏ hàng và đặt hàng chỉ dành cho tài khoản Khách hàng.', 'info');
    return true;
  }, [isManagement, showToast]);

  const [sessionId, setSessionId] = useState(() => newSessionId(product.id));
  const [anchor, setAnchor] = useState<StylistItem>(() => ({
    id: product.id,
    name: product.name,
    brand: extractBrand(product as Product) || undefined,
    categoryId: product.categoryId,
    categoryName: product.categoryName || 'Trang phục chính',
    basePrice: product.basePrice,
    imageUrl: product.imageUrl || FALLBACK_IMAGE,
    stockQuantity: product.stockQuantity ?? 1,
    description: product.description,
    options: productToStylistOptions(product),
  }));
  const [anchorSize, setAnchorSize] = useState('');
  const [anchorColor, setAnchorColor] = useState('');

  const [starterLabel, setStarterLabel] = useState('Bộ sưu tập gợi ý');
  const [starterPicks, setStarterPicks] = useState<StylistItem[]>([]);
  const [hiddenMore, setHiddenMore] = useState(0);
  const [expandAll, setExpandAll] = useState(false);

  const [outfitItems, setOutfitItems] = useState<OutfitEntry[]>([]);
  const [turns, setTurns] = useState<ChatTurn[]>([]);
  const [constraints, setConstraints] = useState<Record<string, unknown>>({});
  const [swappedIds, setSwappedIds] = useState<number[]>([]);

  const [query, setQuery] = useState('');
  const [sending, setSending] = useState(false);
  const [level2Online, setLevel2Online] = useState(false);

  const [profile, setProfile] = useState<StylistProfile>({ ...EMPTY_STYLIST_PROFILE });
  const [draftProfile, setDraftProfile] = useState<StylistProfile>({ ...EMPTY_STYLIST_PROFILE });
  const [profileReady, setProfileReady] = useState(false);
  const [profileOpen, setProfileOpen] = useState(false);

  const [detail, setDetail] = useState<DetailState | null>(null);
  const [picker, setPicker] = useState<PickerState | null>(null);

  const pendingChatRef = useRef<AbortController | null>(null);
  const pendingStarterRef = useRef<AbortController | null>(null);
  const chatScrollRef = useRef<HTMLDivElement | null>(null);
  const catalogRef = useRef(catalog);
  catalogRef.current = catalog;

  const toCartProduct = useCallback(
    (item: StylistItem): Product => {
      if (item.id === product.id) {
        return {
          id: product.id,
          categoryId: product.categoryId,
          categoryName: product.categoryName ?? item.categoryName ?? undefined,
          name: product.name,
          slug: product.slug || `sp-${product.id}`,
          sku: product.sku || `SKU-${product.id}`,
          collectionName: product.collectionName,
          description: product.description || '',
          basePrice: product.basePrice,
          originalPrice: product.originalPrice,
          discountPercent: product.discountPercent,
          imageUrl: product.imageUrl || item.imageUrl || FALLBACK_IMAGE,
          galleryUrls: product.galleryUrls,
          stockQuantity: product.stockQuantity ?? item.stockQuantity ?? 1,
          stockStatus: product.stockStatus || 'InStock',
          rating: product.rating ?? 4.8,
          reviewCount: product.reviewCount ?? 0,
          variants: product.variants,
        };
      }
      const fromCatalog = catalogRef.current.find((p) => p.id === item.id);
      if (fromCatalog) return fromCatalog;
      return {
        id: item.id,
        categoryId: item.categoryId,
        categoryName: item.categoryName || undefined,
        name: item.name,
        slug: `sp-${item.id}`,
        sku: `SKU-${item.id}`,
        description: item.description || '',
        basePrice: item.basePrice,
        imageUrl: item.imageUrl || FALLBACK_IMAGE,
        stockQuantity: item.stockQuantity ?? 1,
        stockStatus: (item.stockQuantity ?? 1) > 0 ? 'InStock' : 'OutOfStock',
        rating: 4.8,
        reviewCount: 0,
      };
    },
    [product]
  );

  // Nạp hồ sơ từ localStorage (chỉ 1 lần trên client)
  useEffect(() => {
    const stored = readStoredProfile();
    setProfile(stored);
    setDraftProfile(stored);
    setProfileReady(true);
  }, []);

  // Kiểm tra trạng thái Mức 2 khi mở trang và khi quay lại tab (sau khi bật trên /cloud)
  const refreshStatus = useCallback(async () => {
    const st = await stylistStudioService.getStatus();
    setLevel2Online(Boolean(st.level2Online));
  }, []);

  useEffect(() => {
    refreshStatus();
    const onFocus = () => refreshStatus();
    window.addEventListener('focus', onFocus);
    return () => window.removeEventListener('focus', onFocus);
  }, [refreshStatus]);

  const loadStarter = useCallback(
    async (prof: StylistProfile, expand: boolean) => {
      pendingStarterRef.current?.abort();
      const ctrl = new AbortController();
      pendingStarterRef.current = ctrl;
      try {
        const res = await stylistStudioService.getStarter(
          product.id,
          isProfileEmpty(prof) ? undefined : prof,
          expand,
          ctrl.signal
        );
        if (ctrl.signal.aborted || pendingStarterRef.current !== ctrl) return;
        if (res.anchor) {
          setAnchor(res.anchor);
          const def = pickLocalOptions(res.anchor, res.suggestedSize?.size || null);
          setAnchorSize((prev) => prev || def.size);
          setAnchorColor((prev) => prev || def.color);
        }
        setStarterLabel(res.sectionLabel || 'Bộ sưu tập gợi ý');
        setStarterPicks(res.picks || []);
        setHiddenMore(res.hiddenMore || 0);
      } catch {
        if (ctrl.signal.aborted) return;
        // Gợi ý phối đồ dự phòng từ danh sách sẵn có khi dịch vụ gợi ý chưa bật
        const localPicks = buildLocalStarter(product, catalogRef.current);
        setStarterLabel('Hoàn thiện set đồ');
        setStarterPicks(localPicks);
        setHiddenMore(0);
      }
    },
    [product]
  );

  // Đổi sản phẩm -> reset phiên chat, giữ nguyên hồ sơ cá nhân, tải lại bộ sưu tập
  useEffect(() => {
    if (!profileReady) return;
    pendingChatRef.current?.abort();
    pendingChatRef.current = null;
    setSessionId(newSessionId(product.id));
    setAnchor({
      id: product.id,
      name: product.name,
      brand: extractBrand(product as Product) || undefined,
      categoryId: product.categoryId,
      categoryName: product.categoryName || 'Trang phục chính',
      basePrice: product.basePrice,
      imageUrl: product.imageUrl || FALLBACK_IMAGE,
      stockQuantity: product.stockQuantity ?? 1,
      description: product.description,
      options: productToStylistOptions(product),
    });
    const initOpts = productToStylistOptions(product);
    setAnchorSize(initOpts.default_size || '');
    setAnchorColor(initOpts.default_color || '');
    setOutfitItems([]);
    setTurns([]);
    setConstraints({});
    setSwappedIds([]);
    setExpandAll(false);
    setDetail(null);
    setPicker(null);
    setProfileOpen(false);
    setQuery('');
    setSending(false);
    loadStarter(profile, false);

    return () => {
      pendingChatRef.current?.abort();
      pendingStarterRef.current?.abort();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [product.id, profileReady]);

  // Cuộn mượt xuống cuối hội thoại khi có tin nhắn mới
  useEffect(() => {
    if (turns.length > 0 && chatScrollRef.current) {
      chatScrollRef.current.scrollTo({
        top: chatScrollRef.current.scrollHeight,
        behavior: 'smooth',
      });
    }
  }, [turns, sending]);

  const suggestedSize = useMemo(
    () => estimateVnSize(profile, anchor.gender),
    [profile, anchor.gender]
  );

  const draftSize = useMemo(
    () => estimateVnSize(draftProfile, anchor.gender),
    [draftProfile, anchor.gender]
  );

  const outfitIds = useMemo(() => new Set(outfitItems.map((x) => x.id)), [outfitItems]);

  const totalOutfitCount = 1 + outfitItems.length;
  const totalOutfitPrice = useMemo(
    () => anchor.basePrice + outfitItems.reduce((s, x) => s + x.basePrice, 0),
    [anchor.basePrice, outfitItems]
  );

  const missingSlots = useMemo(() => {
    const used = new Set<number>([anchor.categoryId, ...outfitItems.map((x) => x.categoryId)]);
    return SLOTS.filter(([cid]) => !used.has(cid)).slice(0, 3);
  }, [anchor.categoryId, outfitItems]);

  const addLineIfMissing = useCallback(
    (item: StylistItem, size: string, color: string) => {
      const specs = buildSpecs(color || undefined, size || undefined);
      const exists = cart.some(
        (c) => c.product.id === item.id && (c.specs || 'Tiêu chuẩn').trim() === specs.trim()
      );
      if (!exists) {
        addToCart(toCartProduct(item), 1, specs);
      }
    },
    [addToCart, cart, toCartProduct]
  );

  const upsertOutfit = useCallback(
    (item: StylistItem, size: string, color: string) => {
      if (item.id === anchor.id) {
        setAnchorSize(size);
        setAnchorColor(color);
        return;
      }
      setOutfitItems((prev) => {
        const idx = prev.findIndex((x) => x.id === item.id);
        const entry: OutfitEntry = { ...item, size, color };
        if (idx >= 0) {
          const next = [...prev];
          next[idx] = entry;
          return next;
        }
        return [...prev, entry];
      });
    },
    [anchor.id]
  );

  const handleOpenPicker = useCallback(
    (mode: PickerState['mode'], item: StylistItem) => {
      if (mode === 'cart' && blockManagement()) return;
      const hasOpts = Boolean(
        item.options && ((item.options.colors?.length || 0) > 0 || (item.options.sizes?.length || 0) > 0)
      );
      const def = pickLocalOptions(item, suggestedSize?.size || null);

      // Nếu sản phẩm không có biến thể thì thực hiện thẳng cho nhanh gọn
      if (!hasOpts && mode !== 'anchor') {
        if (mode === 'outfit') {
          upsertOutfit(item, def.size, def.color);
          showToast(`Đã thêm vào bộ đồ: ${item.name}`, 'success');
        } else {
          addToCart(toCartProduct(item), 1, buildSpecs(def.color || undefined, def.size || undefined));
          showToast(`Đã thêm vào giỏ hàng: ${item.name}`, 'success');
        }
        return;
      }

      const existing = mode === 'outfit' ? outfitItems.find((x) => x.id === item.id) : undefined;
      setPicker({
        mode,
        item,
        size: mode === 'anchor' ? anchorSize || def.size : existing?.size || def.size,
        color: mode === 'anchor' ? anchorColor || def.color : existing?.color || def.color,
      });
      setDetail(null);
      setProfileOpen(false);
    },
    [addToCart, anchorColor, anchorSize, blockManagement, outfitItems, showToast, suggestedSize?.size, toCartProduct, upsertOutfit]
  );

  const handleConfirmPicker = useCallback(() => {
    if (!picker) return;
    const { mode, item, size, color } = picker;
    if (mode === 'anchor') {
      setAnchorSize(size);
      setAnchorColor(color);
      showToast('Đã cập nhật size/màu cho trang phục chính.', 'success');
    } else if (mode === 'outfit') {
      upsertOutfit(item, size, color);
      showToast(`Đã thêm vào bộ đồ: ${item.name}`, 'success');
    } else {
      if (blockManagement()) {
        setPicker(null);
        return;
      }
      addToCart(toCartProduct(item), 1, buildSpecs(color || undefined, size || undefined));
      showToast(`Đã thêm vào giỏ hàng: ${item.name}`, 'success');
    }
    setPicker(null);
  }, [addToCart, blockManagement, picker, showToast, toCartProduct, upsertOutfit]);

  const handleOpenDetail = useCallback(
    async (item: StylistItem) => {
      const def = pickLocalOptions(item, suggestedSize?.size || null);
      setDetail({ ...item, selSize: def.size, selColor: def.color });
      setPicker(null);
      setProfileOpen(false);
      try {
        const full = await stylistStudioService.getProductDetail(item.id);
        const fullDef = pickLocalOptions({ ...item, ...full }, suggestedSize?.size || null);
        setDetail((cur) =>
          cur && cur.id === item.id
            ? { ...item, ...full, selSize: fullDef.size, selColor: fullDef.color }
            : cur
        );
      } catch {
        // Giữ dữ liệu hiện có nếu không lấy thêm chi tiết
      }
    },
    [suggestedSize?.size]
  );

  const handleSendChat = useCallback(
    async (rawText: string) => {
      const text = rawText.trim();
      if (!text || sending) return;
      setDetail(null);
      setPicker(null);
      setProfileOpen(false);
      setQuery('');
      setSending(true);

      pendingChatRef.current?.abort();
      const ctrl = new AbortController();
      pendingChatRef.current = ctrl;

      try {
        const res = await stylistStudioService.chat(
          {
            sessionId,
            query: text,
            anchorId: product.id,
            profile: isProfileEmpty(profile) ? undefined : profile,
          },
          ctrl.signal
        );
        if (ctrl.signal.aborted || pendingChatRef.current !== ctrl) return;
        setLevel2Online(Boolean(res.level2Online));
        setConstraints(res.constraints || {});
        setTurns((prev) => [
          ...prev,
          {
            query: text,
            advice: res.advice || MAINTENANCE_TEXT,
            picks: res.picks || [],
            isMaintenance: Boolean(res.isMaintenance),
          },
        ]);
      } catch {
        if (ctrl.signal.aborted) return;
        setTurns((prev) => [
          ...prev,
          { query: text, advice: MAINTENANCE_TEXT, picks: [], isMaintenance: true },
        ]);
      } finally {
        if (pendingChatRef.current === ctrl) {
          pendingChatRef.current = null;
          setSending(false);
        }
      }
    },
    [product.id, profile, sending, sessionId]
  );

  const handleSwap = useCallback(
    async (oldId: number, turnIdx: number) => {
      const currentList = turnIdx >= 0 ? turns[turnIdx]?.picks || [] : starterPicks;
      const excludeIds = Array.from(
        new Set([...swappedIds, anchor.id, oldId, ...currentList.map((x) => x.id)])
      );
      const maxPrice =
        typeof constraints.max_price === 'number' ? constraints.max_price : null;
      try {
        const res = await stylistStudioService.swapItem({
          anchorId: anchor.id,
          oldProductId: oldId,
          excludeIds,
          profile: isProfileEmpty(profile) ? undefined : profile,
          maxPrice,
        });
        if (!res.found || !res.item) {
          showToast('Hiện đã hết mẫu thay thế tương đương cùng loại còn hàng.', 'info');
          return;
        }
        const replacement = res.item;
        setSwappedIds((prev) => [...prev, oldId]);
        if (turnIdx >= 0) {
          setTurns((prev) =>
            prev.map((t, i) =>
              i === turnIdx
                ? { ...t, picks: t.picks.map((x) => (x.id === oldId ? replacement : x)) }
                : t
            )
          );
        } else {
          setStarterPicks((prev) => prev.map((x) => (x.id === oldId ? replacement : x)));
        }
        showToast(`Đã đổi sang: ${replacement.name}`, 'success');
      } catch {
        showToast('Không thể đổi sản phẩm lúc này, vui lòng thử lại sau.', 'info');
      }
    },
    [anchor.id, constraints.max_price, profile, showToast, starterPicks, swappedIds, turns]
  );

  const handleAddOutfitToCart = useCallback(() => {
    if (blockManagement()) return;
    addToCart(toCartProduct(anchor), 1, buildSpecs(anchorColor || undefined, anchorSize || undefined));
    outfitItems.forEach((it) =>
      addToCart(toCartProduct(it), 1, buildSpecs(it.color || undefined, it.size || undefined))
    );
    showToast(`Đã thêm trọn bộ (${totalOutfitCount} món) vào giỏ hàng.`, 'success');
    setIsCartOpen(true);
  }, [addToCart, anchor, anchorColor, anchorSize, blockManagement, outfitItems, setIsCartOpen, showToast, toCartProduct, totalOutfitCount]);

  const handleCheckoutOutfit = useCallback(() => {
    if (blockManagement()) return;
    addLineIfMissing(anchor, anchorSize, anchorColor);
    outfitItems.forEach((it) => addLineIfMissing(it, it.size, it.color));
    setIsCheckoutOpen(true);
  }, [addLineIfMissing, anchor, anchorColor, anchorSize, blockManagement, outfitItems, setIsCheckoutOpen]);

  const handleSaveProfile = useCallback(() => {
    setProfile(draftProfile);
    try {
      localStorage.setItem(PROFILE_KEY, JSON.stringify(draftProfile));
    } catch {
      // Bỏ qua nếu trình duyệt chặn localStorage
    }
    setProfileOpen(false);
    setSwappedIds([]);
    setExpandAll(false);
    const sz = estimateVnSize(draftProfile, anchor.gender);
    if (isProfileEmpty(draftProfile)) {
      showToast('Chưa có thông số — hệ thống gợi ý bình thường.', 'info');
    } else {
      showToast(
        `Đã lưu hồ sơ (${profileBadge(draftProfile)})${sz ? ` · Size ${sz.size} kiểu Á` : ''}.`,
        'success'
      );
    }
    loadStarter(draftProfile, false);
  }, [anchor.gender, draftProfile, loadStarter, showToast]);

  const handleClearProfile = useCallback(() => {
    const empty = { ...EMPTY_STYLIST_PROFILE };
    setProfile(empty);
    setDraftProfile(empty);
    try {
      localStorage.removeItem(PROFILE_KEY);
    } catch {
      // ignore
    }
    setProfileOpen(false);
    setSwappedIds([]);
    showToast('Đã xóa thông số cá nhân.', 'info');
    loadStarter(empty, false);
  }, [loadStarter, showToast]);

  const toggleDraftStyle = (key: string) => {
    setDraftProfile((prev) => {
      const cur = prev.styles || [];
      return {
        ...prev,
        styles: cur.includes(key) ? cur.filter((x) => x !== key) : [...cur, key],
      };
    });
  };

  const renderCards = (picks: StylistItem[], turnIdx: number) => (
    <div className="ais-cards-grid">
      {picks.map((p, idx) => {
        const added = outfitIds.has(p.id);
        return (
          <div
            key={`${turnIdx}-${p.id}`}
            className="ais-card"
            style={{ animationDelay: `${0.04 + idx * 0.045}s` }}
          >
            <div className="ais-card-media" onClick={() => handleOpenDetail(p)}>
              <img
                src={p.imageUrl || FALLBACK_IMAGE}
                alt={p.name}
                onError={(e) => {
                  (e.currentTarget as HTMLImageElement).src = FALLBACK_IMAGE;
                }}
              />
              <div className="ais-card-overlay" onClick={(e) => e.stopPropagation()}>
                <button
                  type="button"
                  className="ais-ov-btn"
                  onClick={() => handleOpenPicker('cart', p)}
                >
                  Thêm giỏ
                </button>
                <button
                  type="button"
                  className={`ais-ov-btn ais-outfit${added ? ' ais-added' : ''}`}
                  onClick={() => handleOpenPicker('outfit', p)}
                >
                  {added ? 'Đã trong bộ' : 'Vào bộ đồ'}
                </button>
              </div>
            </div>
            <div className="ais-card-body" onClick={() => handleOpenDetail(p)}>
              <div className="ais-card-top">
                <span className="ais-card-cat">{p.categoryName || 'Phối kèm'}</span>
                <button
                  type="button"
                  className="ais-swap-btn"
                  onClick={(e) => {
                    e.stopPropagation();
                    handleSwap(p.id, turnIdx);
                  }}
                >
                  Đổi
                </button>
              </div>
              <div className="ais-card-name" title={p.name}>
                {p.name}
              </div>
              {p.matchReason && <div className="ais-card-reason">{p.matchReason}</div>}
              <div className="ais-card-price">{formatVND(p.basePrice)}</div>
            </div>
          </div>
        );
      })}
    </div>
  );

  const badgeLabel = profileBadge(profile);
  const profileSaved = !isProfileEmpty(profile);
  const activeChips = turns.length > 0 ? CHIPS_NEXT : CHIPS_FIRST;

  return (
    <section
      id="ai-stylist-section"
      className="ais-shell"
      aria-labelledby="ai-stylist-title"
    >
      <div className="ais-studio">
        {/* CỘT TRÁI: HOÀN THIỆN BỘ ĐỒ */}
        <aside className="ais-outfit-panel">
          <div className="ais-outfit-head">
            <h3>Hoàn Thiện Bộ Đồ</h3>
            <span className="ais-count-pill">{totalOutfitCount} món</span>
          </div>

          <div className="ais-outfit-list">
            <div className="ais-outfit-item ais-is-anchor">
              <img
                src={anchor.imageUrl || FALLBACK_IMAGE}
                alt={anchor.name}
                onClick={() => handleOpenDetail(anchor)}
                onError={(e) => {
                  (e.currentTarget as HTMLImageElement).src = FALLBACK_IMAGE;
                }}
              />
              <div className="ais-outfit-info">
                <div className="ais-outfit-tag">Trang phục chính</div>
                <div
                  className="ais-outfit-name"
                  onClick={() => handleOpenDetail(anchor)}
                  title={anchor.name}
                >
                  {anchor.name}
                </div>
                <div className="ais-outfit-variant">{fmtVariant(anchorSize, anchorColor)}</div>
                <div className="ais-outfit-price">{formatVND(anchor.basePrice)}</div>
              </div>
              <button
                type="button"
                className="ais-link-btn"
                onClick={() => handleOpenPicker('anchor', anchor)}
              >
                Chọn size
              </button>
            </div>

            {outfitItems.length === 0 ? (
              <div className="ais-outfit-empty">
                Di chuột vào sản phẩm gợi ý bên phải và chọn <strong>Vào bộ đồ</strong> để ghép vào
                set trang phục của bạn.
              </div>
            ) : (
              outfitItems.map((it) => (
                <div key={it.id} className="ais-outfit-item">
                  <img
                    src={it.imageUrl || FALLBACK_IMAGE}
                    alt={it.name}
                    onClick={() => handleOpenDetail(it)}
                    onError={(e) => {
                      (e.currentTarget as HTMLImageElement).src = FALLBACK_IMAGE;
                    }}
                  />
                  <div className="ais-outfit-info">
                    <div className="ais-outfit-tag">{it.categoryName || 'Phối kèm'}</div>
                    <div
                      className="ais-outfit-name"
                      onClick={() => handleOpenDetail(it)}
                      title={it.name}
                    >
                      {it.name}
                    </div>
                    <div className="ais-outfit-variant">{fmtVariant(it.size, it.color)}</div>
                    <div className="ais-outfit-price">{formatVND(it.basePrice)}</div>
                  </div>
                  <div className="ais-outfit-actions">
                    <button
                      type="button"
                      className="ais-icon-close"
                      aria-label="Gỡ khỏi bộ đồ"
                      onClick={() =>
                        setOutfitItems((prev) => prev.filter((x) => x.id !== it.id))
                      }
                    >
                      ×
                    </button>
                    <button
                      type="button"
                      className="ais-link-btn"
                      onClick={() => handleOpenPicker('outfit', it)}
                    >
                      Đổi size
                    </button>
                  </div>
                </div>
              ))
            )}
          </div>

          {missingSlots.length > 0 && (
            <div className="ais-slots-box">
              <div className="ais-slots-title">Mảnh ghép còn thiếu</div>
              <div className="ais-slots-list">
                {missingSlots.map(([cid, label, prompt]) => (
                  <button
                    key={cid}
                    type="button"
                    className="ais-slot-btn"
                    onClick={() => handleSendChat(prompt)}
                  >
                    Tìm {label}
                  </button>
                ))}
              </div>
            </div>
          )}

          <div className="ais-outfit-footer">
            <div className="ais-total-row">
              <span>Tổng trọn bộ ({totalOutfitCount} món)</span>
              <strong>{formatVND(totalOutfitPrice)}</strong>
            </div>
            <button
              type="button"
              className="ais-btn-primary ais-btn-full"
              onClick={handleCheckoutOutfit}
            >
              Đặt hàng ngay
            </button>
            <button
              type="button"
              className="ais-btn-secondary ais-btn-full"
              onClick={handleAddOutfitToCart}
            >
              Thêm trọn bộ vào giỏ
            </button>
          </div>
        </aside>

        {/* CỘT PHẢI: CHAT STUDIO */}
        <div className="ais-chat-panel">
          <div className="ais-topbar">
            <div className="ais-topbar-left">
              <span className="ais-eyebrow">Aethelgard · AI Stylist</span>
              <h2 id="ai-stylist-title" className="ais-title">
                Trợ Lý Phối Đồ Cá Nhân
              </h2>
              <p className="ais-subtitle">
                Tư vấn phong cách riêng và hoàn thiện trọn bộ trang phục từ kho hàng sẵn có.
              </p>
            </div>
            <div className="ais-top-actions">
              <button
                type="button"
                className={`ais-profile-btn ${profileSaved ? 'ais-is-saved' : 'ais-is-reveal'}`}
                onClick={() => {
                  setDraftProfile({ ...profile, styles: [...(profile.styles || [])] });
                  setProfileOpen((o) => !o);
                  setPicker(null);
                }}
              >
                <span className="ais-reveal-text" data-text={badgeLabel}>
                  {badgeLabel}
                </span>
              </button>
              <button
                type="button"
                className="ais-pill-btn"
                onClick={() => {
                  if (blockManagement()) return;
                  setIsCartOpen(true);
                }}
              >
                <svg
                  width="14"
                  height="14"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="1.5"
                  strokeLinecap="square"
                  aria-hidden="true"
                >
                  <path d="M6 8h12l1 12H5L6 8z" />
                  <path d="M9 8V6a3 3 0 0 1 6 0v2" />
                </svg>
                <span>Giỏ hàng</span>
                <span className="ais-cart-badge">{totalQty}</span>
              </button>
            </div>
          </div>

          {/* POPOVER NỔI 2 CHIỀU: CHO TÔI HIỂU BẠN HƠN */}
          <div
            className={`ais-popover-wrap ${profileOpen ? 'ais-open' : 'ais-closed'}`}
            aria-hidden={!profileOpen}
          >
            <div className="ais-popover-card">
              <div className="ais-prof-head">
                <div>
                  <div className="ais-prof-title">Cho tôi hiểu bạn hơn</div>
                  <div className="ais-prof-sub">
                    Tùy chọn — giúp gợi ý sát phom dáng hơn, không bắt buộc
                  </div>
                </div>
                <button
                  type="button"
                  className="ais-icon-close"
                  aria-label="Đóng"
                  onClick={() => setProfileOpen(false)}
                >
                  ×
                </button>
              </div>

              <div>
                <span className="ais-prof-label">Giới tính ưu tiên</span>
                <div className="ais-prof-pills">
                  {(
                    [
                      ['', 'Theo sản phẩm'],
                      ['F', 'Nữ'],
                      ['M', 'Nam'],
                    ] as const
                  ).map(([val, lbl]) => (
                    <button
                      key={lbl}
                      type="button"
                      className={`ais-prof-pill${draftProfile.gender === val ? ' ais-active' : ''}`}
                      onClick={() => setDraftProfile((p) => ({ ...p, gender: val }))}
                    >
                      {lbl}
                    </button>
                  ))}
                </div>
              </div>

              <div className="ais-prof-grid2">
                <div>
                  <label className="ais-prof-label" htmlFor="ais-height">
                    Chiều cao (cm)
                  </label>
                  <input
                    id="ais-height"
                    className="ais-prof-input"
                    type="number"
                    min={130}
                    max={215}
                    placeholder="VD: 158"
                    value={draftProfile.height_cm ?? ''}
                    onChange={(e) =>
                      setDraftProfile((p) => ({
                        ...p,
                        height_cm: e.target.value ? Number(e.target.value) : null,
                      }))
                    }
                  />
                </div>
                <div>
                  <label className="ais-prof-label" htmlFor="ais-weight">
                    Cân nặng (kg)
                  </label>
                  <input
                    id="ais-weight"
                    className="ais-prof-input"
                    type="number"
                    min={30}
                    max={160}
                    placeholder="VD: 48"
                    value={draftProfile.weight_kg ?? ''}
                    onChange={(e) =>
                      setDraftProfile((p) => ({
                        ...p,
                        weight_kg: e.target.value ? Number(e.target.value) : null,
                      }))
                    }
                  />
                </div>
              </div>

              <div className={`ais-size-preview${draftSize ? ' ais-has-size' : ''}`}>
                {draftSize
                  ? `Size quần áo gợi ý: ${draftSize.size} (tham khảo · kiểu Á) — ${draftSize.note}`
                  : 'Nhập chiều cao hoặc cân nặng để xem size kiểu Á (không bắt buộc).'}
              </div>

              <div>
                <span className="ais-prof-label">Độ ôm mong muốn (áp dụng cho quần áo)</span>
                <div className="ais-prof-pills">
                  {Object.entries(FIT_LABELS).map(([k, v]) => (
                    <button
                      key={k}
                      type="button"
                      className={`ais-prof-pill${draftProfile.fit_pref === k ? ' ais-active' : ''}`}
                      onClick={() =>
                        setDraftProfile((p) => ({
                          ...p,
                          fit_pref: (p.fit_pref === k ? '' : k) as StylistProfile['fit_pref'],
                        }))
                      }
                    >
                      {v}
                    </button>
                  ))}
                </div>
              </div>

              <div>
                <span className="ais-prof-label">Phong cách yêu thích</span>
                <div className="ais-prof-pills">
                  {Object.entries(STYLE_LABELS).map(([k, v]) => (
                    <button
                      key={k}
                      type="button"
                      className={`ais-prof-pill${
                        (draftProfile.styles || []).includes(k) ? ' ais-active' : ''
                      }`}
                      onClick={() => toggleDraftStyle(k)}
                    >
                      {v}
                    </button>
                  ))}
                </div>
              </div>

              <div>
                <span className="ais-prof-label">Ngân sách quen thuộc</span>
                <div className="ais-prof-pills">
                  {Object.entries(BUDGET_LABELS).map(([k, v]) => (
                    <button
                      key={k || 'all'}
                      type="button"
                      className={`ais-prof-pill${draftProfile.budget_tier === k ? ' ais-active' : ''}`}
                      onClick={() =>
                        setDraftProfile((p) => ({
                          ...p,
                          budget_tier: k as StylistProfile['budget_tier'],
                        }))
                      }
                    >
                      {v}
                    </button>
                  ))}
                </div>
              </div>

              <div className="ais-prof-actions">
                <button
                  type="button"
                  className="ais-link-btn ais-danger"
                  onClick={handleClearProfile}
                >
                  Xóa thông số
                </button>
                <div style={{ display: 'flex', gap: 6 }}>
                  <button
                    type="button"
                    className="ais-btn-secondary"
                    style={{ padding: '5px 12px' }}
                    onClick={() => setProfileOpen(false)}
                  >
                    Để sau
                  </button>
                  <button
                    type="button"
                    className="ais-btn-primary"
                    style={{ padding: '5px 14px' }}
                    onClick={handleSaveProfile}
                  >
                    Áp dụng
                  </button>
                </div>
              </div>
            </div>
          </div>

          {/* XEM NHANH SẢN PHẨM */}
          {detail && (
            <div className="ais-inline-panel">
              <div className="ais-inline-head">
                <button
                  type="button"
                  className="ais-pill-btn"
                  onClick={() => setDetail(null)}
                >
                  ← Quay lại hội thoại
                </button>
                <span style={{ fontSize: 11.5, fontWeight: 700, color: '#64748b' }}>
                  Còn {detail.stockQuantity ?? 0} sản phẩm
                </span>
              </div>
              <div className="ais-detail-grid">
                <div className="ais-detail-media">
                  <img
                    src={detail.imageUrl || FALLBACK_IMAGE}
                    alt={detail.name}
                    onError={(e) => {
                      (e.currentTarget as HTMLImageElement).src = FALLBACK_IMAGE;
                    }}
                  />
                </div>
                <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                  <div className="ais-detail-meta">
                    {detail.brand || 'Aethelgard'} · {detail.categoryName || ''}
                  </div>
                  <div className="ais-detail-title">{detail.name}</div>
                  <div className="ais-detail-price">{formatVND(detail.basePrice)}</div>
                  <div className="ais-detail-desc">
                    {detail.description ||
                      'Thiết kế cao cấp từ bộ sưu tập tuyển chọn tại Aethelgard Mall.'}
                  </div>
                  {(detail.options?.colors?.length || 0) > 0 && (
                    <div className="ais-var-row">
                      {detail.options!.colors.map((c) => (
                        <button
                          key={c.value}
                          type="button"
                          disabled={c.stock <= 0}
                          className={`ais-var-pill${detail.selColor === c.value ? ' ais-active' : ''}`}
                          onClick={() =>
                            setDetail((cur) => (cur ? { ...cur, selColor: c.value } : cur))
                          }
                        >
                          {c.value}
                        </button>
                      ))}
                    </div>
                  )}
                  {(detail.options?.sizes?.length || 0) > 0 && (
                    <div className="ais-var-row">
                      {detail.options!.sizes.map((s) => (
                        <button
                          key={s.value}
                          type="button"
                          disabled={s.stock <= 0}
                          className={`ais-var-pill${detail.selSize === s.value ? ' ais-active' : ''}`}
                          onClick={() =>
                            setDetail((cur) => (cur ? { ...cur, selSize: s.value } : cur))
                          }
                        >
                          {s.value}
                        </button>
                      ))}
                    </div>
                  )}
                  <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, marginTop: 4 }}>
                    <button
                      type="button"
                      className="ais-btn-primary"
                      onClick={() => {
                        if (blockManagement()) return;
                        if (detail.id === anchor.id) {
                          setAnchorSize(detail.selSize);
                          setAnchorColor(detail.selColor);
                          addLineIfMissing(anchor, detail.selSize, detail.selColor);
                          outfitItems.forEach((it) => addLineIfMissing(it, it.size, it.color));
                        } else {
                          upsertOutfit(detail, detail.selSize, detail.selColor);
                          addLineIfMissing(anchor, anchorSize, anchorColor);
                          outfitItems
                            .filter((it) => it.id !== detail.id)
                            .forEach((it) => addLineIfMissing(it, it.size, it.color));
                          addLineIfMissing(detail, detail.selSize, detail.selColor);
                        }
                        setDetail(null);
                        setIsCheckoutOpen(true);
                      }}
                    >
                      Đặt hàng ngay
                    </button>
                    <button
                      type="button"
                      className="ais-btn-secondary"
                      onClick={() => {
                        if (blockManagement()) return;
                        addToCart(
                          toCartProduct(detail),
                          1,
                          buildSpecs(detail.selColor || undefined, detail.selSize || undefined)
                        );
                        showToast(`Đã thêm vào giỏ hàng: ${detail.name}`, 'success');
                      }}
                    >
                      Thêm giỏ hàng
                    </button>
                    <button
                      type="button"
                      className="ais-pill-btn"
                      onClick={() => {
                        upsertOutfit(detail, detail.selSize, detail.selColor);
                        showToast(`Đã thêm vào bộ đồ: ${detail.name}`, 'success');
                      }}
                    >
                      {outfitIds.has(detail.id) ? 'Đã trong bộ đồ' : 'Vào bộ đồ'}
                    </button>
                    <Link
                      href={`/product-detail/${detail.id}`}
                      className="ais-pill-btn"
                    >
                      Xem chi tiết ↗
                    </Link>
                  </div>
                </div>
              </div>
            </div>
          )}

          {/* CHỌN PHIÊN BẢN GỌN */}
          {picker && !detail && (
            <div className="ais-inline-panel">
              <div className="ais-picker-head">
                <img
                  src={picker.item.imageUrl || FALLBACK_IMAGE}
                  alt={picker.item.name}
                  onError={(e) => {
                    (e.currentTarget as HTMLImageElement).src = FALLBACK_IMAGE;
                  }}
                />
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div className="ais-outfit-tag">
                    {picker.mode === 'cart'
                      ? 'Chọn phiên bản — Thêm giỏ hàng'
                      : picker.mode === 'outfit'
                        ? 'Chọn phiên bản — Hoàn thiện bộ đồ'
                        : 'Chọn phiên bản — Trang phục chính'}
                  </div>
                  <div
                    style={{
                      fontWeight: 700,
                      fontSize: 12.5,
                      whiteSpace: 'nowrap',
                      overflow: 'hidden',
                      textOverflow: 'ellipsis',
                    }}
                  >
                    {picker.item.name}
                  </div>
                  <div style={{ fontWeight: 800, fontSize: 12, color: '#6351b8' }}>
                    {formatVND(picker.item.basePrice)}
                  </div>
                </div>
                <button
                  type="button"
                  className="ais-icon-close"
                  aria-label="Đóng"
                  onClick={() => setPicker(null)}
                >
                  ×
                </button>
              </div>
              {(picker.item.options?.colors?.length || 0) > 0 && (
                <div className="ais-var-row" style={{ marginBottom: 7 }}>
                  {picker.item.options!.colors.map((c) => (
                    <button
                      key={c.value}
                      type="button"
                      disabled={c.stock <= 0}
                      className={`ais-var-pill${picker.color === c.value ? ' ais-active' : ''}`}
                      onClick={() =>
                        setPicker((cur) => (cur ? { ...cur, color: c.value } : cur))
                      }
                    >
                      {c.value}
                    </button>
                  ))}
                </div>
              )}
              {(picker.item.options?.sizes?.length || 0) > 0 && (
                <div className="ais-var-row" style={{ marginBottom: 7 }}>
                  {picker.item.options!.sizes.map((s) => (
                    <button
                      key={s.value}
                      type="button"
                      disabled={s.stock <= 0}
                      className={`ais-var-pill${picker.size === s.value ? ' ais-active' : ''}`}
                      onClick={() =>
                        setPicker((cur) => (cur ? { ...cur, size: s.value } : cur))
                      }
                    >
                      {s.value}
                    </button>
                  ))}
                </div>
              )}
              <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
                <button
                  type="button"
                  className="ais-btn-secondary"
                  onClick={() => setPicker(null)}
                >
                  Hủy
                </button>
                <button
                  type="button"
                  className="ais-btn-primary"
                  onClick={handleConfirmPicker}
                >
                  {picker.mode === 'cart'
                    ? 'Thêm vào giỏ'
                    : picker.mode === 'outfit'
                      ? 'Thêm vào bộ đồ'
                      : 'Lưu lựa chọn'}
                </button>
              </div>
            </div>
          )}

          {/* LUỒNG HỘI THOẠI LIÊN TỤC */}
          {!detail && (
            <div ref={chatScrollRef} className="ais-chat-scroll" aria-live="polite">
              {turns.length === 0 ? (
                <div className="ais-turn">
                  <div className="ais-bubble-ai">
                    Kính chào quý khách. Tôi là trợ lý phối đồ cá nhân tại{' '}
                    <strong>Aethelgard Mall</strong>. Hãy chọn một dịp mặc bên dưới hoặc chia sẻ
                    phong cách, ngân sách và kích thước mong muốn để nhận gợi ý phù hợp.
                  </div>
                  <div className="ais-section-label">{starterLabel}</div>
                  {starterPicks.length > 0 && renderCards(starterPicks, -1)}
                  {hiddenMore > 0 && (
                    <div>
                      <button
                        type="button"
                        className="ais-slot-btn"
                        onClick={() => {
                          setExpandAll(true);
                          loadStarter(profile, true);
                        }}
                      >
                        Xem thêm {hiddenMore} món cùng dòng
                      </button>
                    </div>
                  )}
                  {expandAll && starterPicks.length > 6 && (
                    <div>
                      <button
                        type="button"
                        className="ais-slot-btn"
                        onClick={() => {
                          setExpandAll(false);
                          loadStarter(profile, false);
                        }}
                      >
                        Thu gọn bộ sưu tập
                      </button>
                    </div>
                  )}
                </div>
              ) : (
                <>
                  {turns.map((t, idx) => (
                    <div key={`${idx}-${t.query}`} className="ais-turn">
                      <div className="ais-bubble-user">{t.query}</div>
                      <div
                        className={`ais-bubble-ai${t.isMaintenance ? ' ais-maint' : ''}`}
                      >
                        {t.advice}
                      </div>
                      {t.picks.length > 0 && renderCards(t.picks, idx)}
                    </div>
                  ))}
                  {sending && (
                    <div className="ais-bubble-ai">
                      <span className="ais-thinking">
                        <span className="ais-t-dot" />
                        <span className="ais-t-dot" style={{ animationDelay: '0.16s' }} />
                        <span className="ais-t-dot" style={{ animationDelay: '0.32s' }} />
                        Đang phối đồ và kiểm tra tồn kho...
                      </span>
                    </div>
                  )}
                </>
              )}
            </div>
          )}

          {/* CHIP GỢI Ý & THANH NHẬP TIN NHẮN */}
          <div className="ais-chips-row">
            {activeChips.map((chip) => (
              <button
                key={chip}
                type="button"
                className="ais-chip"
                disabled={sending}
                onClick={() => handleSendChat(chip)}
              >
                {chip}
              </button>
            ))}
          </div>

          <form
            className="ais-input-row"
            onSubmit={(e) => {
              e.preventDefault();
              handleSendChat(query);
            }}
          >
            <input
              className="ais-chat-input"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Mô tả dịp mặc, phong cách, ngân sách hoặc size mong muốn..."
              aria-label="Mô tả dịp mặc hoặc yêu cầu phối đồ"
            />
            <button type="submit" className="ais-btn-primary" disabled={sending}>
              {sending ? 'Đang gửi...' : 'Gửi'}
            </button>
          </form>
        </div>
      </div>

      {/* VẠCH TRẠNG THÁI SIÊU NHỎ 44px × 3px */}
      <div className="ais-dash-wrap">
        <div
          className={`ais-level-dash${level2Online ? ' ais-is-online' : ''}`}
          role="status"
          aria-label={
            level2Online ? 'Trạng thái: Đang bật chế độ nâng cao' : 'Trạng thái: Chế độ cơ bản'
          }
          title={
            level2Online ? 'Đang bật chế độ nâng cao' : 'Chế độ cơ bản'
          }
        />
      </div>
    </section>
  );
};
