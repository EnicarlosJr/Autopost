export type SchoolSection = 'coletivo' | 'individual';

export type SchoolOption = {
  slot: number; label: string; buy_qty: number; watch: boolean; last_error: string;
  /** Quantidade calculada pelo pedido da escola x embalagem do anúncio (falso quando você digitou). */
  qty_auto: boolean; auto_qty: number | null; qty_note: string;
  auto: boolean;   // escolhida pelo piloto automático (a busca do dia pode trocar); falso = fixada por você
  product_id: number; title: string; status: string; price: number | null; original_price: number | null; price_note: string;
  store: string; image_url: string; image_source_url: string; original_url: string; affiliate_url: string;
  has_affiliate_link: boolean; catalog_id: string; captured_at: string | null;
  regular_price: number | null; price_conditions: string; coupon?: string; unavailable: boolean; affiliate_ok: boolean | null;
};

export type SchoolSuggestion = {
  listing_id: number; external_id: string; url: string; link: string; title: string; price: number; original_price: number | null;
  price_note: string; regular_price?: number | null; image_url: string; seller: string; rating: number | null; sold: number | null; official_store: boolean;
  fulfillment: boolean; free_shipping: boolean; catalog_product_id: string | null; score: number; signals: string[];
  /** Quantas vezes comprar para cumprir o pedido da escola e o custo total (preço do cartão x quantidade). */
  buy_qty?: number; cost?: number; qty_note?: string;
};

export type SchoolSearch = {
  id: number; status: 'queued' | 'running' | 'done' | 'no_results' | 'failed'; reason: string; error: string;
  created_at: string | null; finished_at: string | null; result_count: number; accepted: number; rejected: number;
  reasons: Record<string, number>; slots: Record<string, SchoolSuggestion[]>; cheaper: SchoolSuggestion[]; auto_changes?: number;
};

export type SharedProductUse = {list_id: number; school: string; grade: string; year: number; item_id: number; item_name: string; slot: number; label: string};
export type SharedProduct = Omit<SchoolOption, 'slot' | 'label' | 'buy_qty' | 'qty_auto' | 'auto_qty' | 'qty_note' | 'watch' | 'auto'> & {uses: SharedProductUse[]; errors: string[]};

/** O mesmo item (mesmo nome e cor) em outra lista sua. */
export type SameItem = {item_id: number; list_id: number; school: string; grade: string; year: number; section: SchoolSection; linked: boolean; options: number};

export type SchoolItem = {id: number; section: SchoolSection; name: string; requested: string; color: string; position: number; options: SchoolOption[]; search: SchoolSearch | null;
  /** Editar junto: escolher um produto aqui leva o mesmo produto aos itens iguais das outras listas. */
  linked: boolean; max_options: number; same: SameItem[]};

export type SchoolTotals = Record<string, {min: number; max: number; items: number; priced: number}>;

export type SchoolListSummary = {
  id: number; school: string; grade: string; year: number; notes: string; refresh_hours: number; refresh_times?: string;
  totals: SchoolTotals; oldest_capture: string | null; missing_links: number; empty_items: number; item_count?: number;
  broken_links: number; unavailable: number; suggestions: number; no_price?: number;
  public: boolean; turmas: string[]; contact: string; public_url: string; page_url: string; visitors: number;
};

export type SchoolList = SchoolListSummary & {items: SchoolItem[]};

export type SchoolVisitor = {
  id: number; list_id: number | null; school: string; student_name: string; turma: string; visits: number;
  created_at: string | null; last_seen_at: string | null;
};

export type AutopilotPlace = {list_id: number; item_id: number; school: string; grade: string};
export type AutopilotSearch = {
  id: number; item_id: number; list_id: number; name: string; color: string; status: string; reason: string; finished_at: string;
  term: string; read: number; accepted: number; changed: number; error: string; rejected: Record<string, number>;
};
export type Autopilot = {
  recent: AutopilotSearch[];
  enabled: boolean; round_start: string; requests: number; items: number; searched_today: number; queued: number; failed_today: number; last_pickup_at: string | null; stalled: boolean;
  auto_options: number; pinned_options: number;
  empty: {name: string; color: string; requested: string; where: AutopilotPlace[]; search: string | null; error: string; rejected: Record<string, number>}[];
  pinned_unavailable: {name: string; item_id: number; list_id: number; slot: number; title: string; school: string; grade: string}[];
  missing_links: {product_id: number; title: string; original_url: string; affiliate_url: string; items: number}[];
};
