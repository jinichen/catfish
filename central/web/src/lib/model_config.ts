import { isHexColor } from "./modelPalette";

/** 模型配置管理 (7/30) — /api/admin/models/* 的前端调用.
 *
 * 跟已有的两处模型相关接口区分清楚, 三者不是一回事:
 *
 *   /v1/catalog          匿名, 只返展示字段 (名字/能力), 给聊天页选模型用
 *   /api/v1/models       员工可见的模型列表 (经 RBAC 过滤)
 *   /api/admin/models    **本文件**. sysadmin only, 返完整配置含 upstream
 *                        (api_base / api_key_env 这类部署细节)
 *
 * 之所以要单独一套: 前两个都不能暴露 upstream —— 那里面是内网地址和
 * 环境变量名。而管理界面必须能看能改。
 */

import { api } from "./api";

/** 上游 LLM 端点. 对应后端 UpstreamConfig. */
export interface Upstream {
  /** 必须带 provider 前缀, 如 openai/qwen-plus、gemini/gemini-2.5-pro */
  model: string;
  /** 只有 OpenAI 兼容的自建端点才需要填 */
  /** 引用的供应商 id (8/1)。新形态只写它, 端点和 key 从供应商合并进来。
   *
   * 跟后端 UpstreamConfig.provider 一一对应 —— 那边**必须**有这个字段,
   * 否则 pydantic 会把它当额外字段静默丢掉 (8/1 实测到的)。 */
  provider?: string | null;
  api_base?: string | null;
  /** 读哪个环境变量拿 key —— **key 本身不进配置**, 只存变量名。
   *
   * ⚠ 可选。选了供应商的模型**根本没有这个键** —— 迁移时写进库的 upstream
   *   就是 `{model, provider}` 两项 (provider_store.py:229), 而
   *   GET /api/admin/models 返回的是**库里原样**, 不是合并后的运行时配置
   *   (admin_models_router.py:267 有说明: 返回合并/插值后的值, 等于管理员
   *   编辑一次就把占位符烤成字面量)。
   *
   *   8/1 这里原来标的是必填 `string`, 于是 TS 不会逼人做判空,
   *   validateModel 里一句 `m.upstream.api_key_env.trim()` 对着 undefined
   *   直接抛 TypeError —— 而它在 async save() 里, 异常变成 rejected promise
   *   被 `void save()` 丢掉, 表现就是**点保存毫无反应**。 */
  api_key_env?: string;
  /** 强制覆盖的请求参数, 客户端传什么都会被替换 */
  param_overrides?: Record<string, unknown>;
  /** auto = 思考开关仅在强制工具调用时生效，其它参数保持全请求覆盖。 */
  param_overrides_scope?: "auto" | "all" | "forced_tool_choice";
  timeout?: number;
}

/** 失败切换的原因。跟网关 fallback_reasons.py 的 LABELS 一一对应 (那边把上游的报错归到这六类)。 */
export type FallbackReason = "rate_limit" | "balance" | "upstream" | "connection" | "timeout" | "content";
export const FALLBACK_REASONS: { key: FallbackReason; label: string; hint: string }[] = [
  { key: "rate_limit", label: "限流", hint: "请求太频繁或超过上游的用量限制（429）" },
  { key: "balance", label: "余额或额度用完", hint: "欠费、余额不足、免费额度用完" },
  { key: "upstream", label: "上游故障", hint: "上游返回 500 / 502 / 503" },
  { key: "connection", label: "连不上", hint: "网络不通、连接被断开" },
  { key: "timeout", label: "超时", hint: "超过这个模型设的等待时间，或上游返回 504" },
  { key: "content", label: "内容审核拦截", hint: "上游的内容审核不让回答" },
];
/** 新加备用模型时默认勾的 (网关 DEFAULT_REASONS) */
export const DEFAULT_REASONS: FallbackReason[] = ["rate_limit", "upstream", "connection", "timeout"];
/** 最多几个备用 (网关 fallback.MAX_BACKUPS) */
export const MAX_BACKUPS = 2;

/** 失败切换. 空 chain = 不切换. */
export interface Fallback {
  on_errors?: FallbackReason[];
  chain?: string[];
}

export interface BackupTestResult { model: string; ok: boolean; ms?: number; problem?: string }

export interface ModelSwitchRow {
  ts: number;
  user: string;
  from_model: string;
  /** 空 = 备用也都没成 */
  to_model: string;
  reason: string;
  reason_label: string;
  steps: { model: string; result: string }[];
}

/** 上游限速 (preflight 用) */
export interface RateLimits {
  tpm?: number | null;
  rpm?: number | null;
  rpd?: number | null;
  tpd?: number | null;
  tier?: string | null;
}

/** 一个模型的完整配置. 对应后端 ModelConfig. */
export interface ModelConfig {
  name: string;
  tier: "private" | "public";
  display_name: string;
  mode: ModelMode;
  default: boolean;
  upstream: Upstream;
  context_window?: number | null;
  max_output_tokens?: number | null;
  supports_tool_use: boolean;
  supports_streaming: boolean;
  supports_vision: boolean;
  recommended_for: string[];
  cost_tier: "free" | "paid";
  fallback?: Fallback | null;
  rate_limits?: RateLimits | null;
  // 7/30: 展示与计价. 原本硬编码在 lib/modelDisplay.ts —— 模型能在界面上
  // 增删改之后, 那样会让新加的模型显示"未知模型"、成本按兜底价 0.001 算,
  // 而真实单价跨度 0.00005~0.0218 差 400 倍。
  price_per_1k_tokens?: number | null;
  // 10/29: 三段计价。price_per_1k_tokens 当「输入单价」; 这两个不填时同输入单价,
  // 所以只填一个单价的老配置算出来跟以前一样。
  price_output_per_1k?: number | null;
  price_cache_read_per_1k?: number | null;
  color?: string | null;
  dot_emoji?: string | null;
  /** 11/17 出图 / 出视频的单价: 元 / 张 (图片) 或 元 / 秒 (视频)。对话 / 向量模型不用。 */
  price_per_unit?: number | null;
  /** 11/17 出图 / 出视频的附加配置 (后端 media_config.MediaConfig)。 */
  media?: MediaConfig | null;
}

/** 11/17 模型用途: 原来只有对话 / 向量, 加了文生图、图生图、文生视频、图生视频。 */
export type ModelMode =
  | "chat"
  | "embedding"
  | "text_to_image"
  | "image_to_image"
  | "text_to_video"
  | "image_to_video";

export const MODE_LABEL: Record<ModelMode, string> = {
  chat: "对话",
  embedding: "向量",
  text_to_image: "文生图",
  image_to_image: "图生图（改图）",
  text_to_video: "文生视频",
  image_to_video: "图生视频",
};

export function isMediaMode(mode: string | undefined | null): boolean {
  return mode === "text_to_image" || mode === "image_to_image" || mode === "text_to_video" || mode === "image_to_video";
}

export function isVideoMode(mode: string | undefined | null): boolean {
  return mode === "text_to_video" || mode === "image_to_video";
}

/** 计费单位: 图片按张, 视频按秒 */
export function modeUnit(mode: string | undefined | null): string {
  return isVideoMode(mode) ? "秒" : "张";
}

/** 出图 / 出视频的附加配置, 全部可选 (对应后端 MediaConfig)。 */
export interface MediaConfig {
  /** 每次调用默认带给上游的参数 (百炼放进 parameters), 员工请求里的同名参数优先 */
  params?: Record<string, unknown>;
  /** 图片画幅 → 尺寸 (landscape / square / portrait); 视频可写 "720P/16:9" */
  sizes?: Record<string, string>;
  max_input_images?: number | null;
  min_duration?: number | null;
  max_duration?: number | null;
  default_duration?: number | null;
  resolutions?: string[];
  size_param?: "size" | "resolution" | "resolution_ratio" | null;
  /** 首帧图怎么传: input.img_url (万相 2.x) 或 input.media first_frame (万相 3.0) */
  image_input?: "img_url" | "first_frame" | null;
  audio?: boolean | null;
}

export interface ModelListResponse {
  ok: boolean;
  /** false = 没配库, 模型来自 models.yaml, 只读 —— 界面要据此禁用编辑 */
  editable: boolean;
  revision: number | null;
  /** 失败切换总开关, 默认关。关着时各模型配的备用不生效。 */
  auto_fallback: boolean;
  /** 哪些模型的 ${VAR} 没解析成功 (模型名 → 说明).
   *
   * 这类模型仍在列表里、也仍会被员工选到, 但调用时必然失败。不显示的话
   * "这个模型为什么不工作"在界面上没有任何线索, 只有服务器日志里一行。 */
  config_errors?: Record<string, string>;
  /** 每个模型引用的那个 key 环境变量, 在**服务器上**到底设没设.
   *
   * 这是管理员问得最多的那个问题 ——「我把变量名填进去了, 生效了吗」。
   * 答案既不在这份配置里也不在数据库里, 而在服务器的 .env 里。
   * 只有 true/false, 不含 key 的任何内容。 */
  api_key_configured?: Record<string, boolean>;
  /** 9/23: 两个 mode 各自生效中的默认 —— 跟行上的 default 标志不完全一样:
   *  只有一个向量模型时它就是默认, 不用勾; 对话模型没人勾时是第一个。
   *  徽章按这个显示, 否则"没勾但实际就是它"看起来像没有默认。 */
  effective_defaults?: { chat: string | null; embedding: string | null } & Partial<Record<ModelMode, string | null>>;
  models: ModelConfig[];
}

/** 这个备用模型能不能配。规则跟网关 fallback.pair_problem 一样 (那边保存时也会拦)。 */
export function backupProblem(primary: ModelConfig, name: string, all: ModelConfig[]): string | null {
  if (name === primary.name) return "不能选自己";
  const c = all.find((m) => m.name === name);
  if (!c) return "这个模型不存在";
  if (c.mode !== primary.mode) return "用途不同";
  if (primary.tier !== "public" && c.tier === "public") return "内网模型不能切到公网";
  return null;
}

/** 能配, 但有些请求它接不住、到时会跳过 —— 选的时候就说清楚。 */
export function backupWarnings(primary: ModelConfig, name: string, all: ModelConfig[]): string[] {
  const c = all.find((m) => m.name === name);
  if (!c) return [];
  const out: string[] = [];
  if (primary.supports_vision && !c.supports_vision) out.push("不支持图片，带图的对话会跳过它");
  if (!c.supports_tool_use) out.push("不支持工具，小鲶对话基本都带工具，会跳过它");
  if (c.context_window && (!primary.context_window || c.context_window < primary.context_window))
    out.push(`上下文 ${fmtTokens(c.context_window)}，比原模型小，长对话会跳过它`);
  return out;
}

const fmtTokens = (n: number) => (n >= 1_000_000 ? `${+(n / 1_000_000).toFixed(1)}M` : `${Math.round(n / 1000)}K`);

export interface PutResponse {
  ok: boolean;
  name: string;
  created: boolean;
  revision: number | null;
}

export interface DeleteResponse {
  ok: boolean;
  name: string;
  deleted: boolean;
  /** 删掉的是默认模型时, 后端自动指定的新默认 */
  promoted_default: string | null;
  revision: number | null;
}

export const modelConfigApi = {
  list: () => api.get<ModelListResponse>("/api/admin/models"),

  /** `confirm_reindex` 不是模型字段, 是这次请求的确认位: 把默认向量模型换成
   *  另一个时后端要求它为 true (换向量模型 = 已算好的向量作废)。后端会把它
   *  从 body 里摘掉, 不进库。 */
  put: (name: string, cfg: ModelConfig, opts?: { confirm_reindex?: boolean }) =>
    api.put<PutResponse>(`/api/admin/models/${encodeURIComponent(name)}`, {
      ...cfg,
      ...(opts?.confirm_reindex ? { confirm_reindex: true } : {}),
    }),

  remove: (name: string) =>
    api.delete<DeleteResponse>(`/api/admin/models/${encodeURIComponent(name)}`),

  setFallback: (enabled: boolean) =>
    api.put<{ ok: boolean; enabled: boolean }>("/api/admin/model-fallback", { enabled }),

  /** 按编辑框里的 (还没保存的) 顺序, 真的问一遍每个备用模型 */
  testFallback: (m: ModelConfig, chain: string[]) =>
    api.post<{ ok: boolean; results: BackupTestResult[] }>("/api/admin/model-fallback-test", {
      name: m.name, tier: m.tier, mode: m.mode, chain,
    }),

  switches: () => api.get<{ ok: boolean; switches: ModelSwitchRow[] }>("/api/admin/model-switches"),

  /** 重排。路径是 model-order 不是 models/_order —— 后者会被 {name} 抢先匹配 */
  reorder: (names: string[]) =>
    api.put<{ ok: boolean; revision: number | null }>("/api/admin/model-order", {
      names,
    }),
};

/** 新建模型时的初值. 挑的是"填了就能用"的最小集合. */
export function emptyModel(): ModelConfig {
  return {
    name: "",
    tier: "public",
    display_name: "",
    mode: "chat",
    default: false,
    upstream: {
      model: "",
      api_base: "",
      api_key_env: "",
      timeout: 60,
      param_overrides_scope: "auto",
    },
    context_window: null,
    max_output_tokens: null,
    supports_tool_use: false,
    supports_streaming: true,
    supports_vision: false,
    recommended_for: [],
    cost_tier: "paid",
    fallback: null,
    rate_limits: null,
    price_per_1k_tokens: null,
    price_output_per_1k: null,
    price_cache_read_per_1k: null,
    color: null,
    dot_emoji: null,
  };
}

/** 合法的 POSIX 环境变量名。跟后端 admin_models_router._ENV_NAME_RE 同一条。 */
function isEnvName(v: string): boolean {
  return /^[A-Za-z_][A-Za-z0-9_]*$/.test(v) && v.length <= 64;
}

/** 提交前的本地校验.
 *
 * 后端也会校验 (同一个 pydantic 模型), 这里做一遍是为了**在点保存之前**就
 * 把问题说清楚 —— 而不是等一个 400 回来再解析 detail。两边都要有:
 * 只有前端校验会被绕过, 只有后端校验则填错要等一个来回。
 */
export function validateModel(m: ModelConfig): string[] {
  const errs: string[] = [];
  if (!m.name.trim()) errs.push("模型 ID 不能为空");
  else if (!/^[a-zA-Z0-9._-]+$/.test(m.name))
    errs.push("模型 ID 只能用字母、数字、点、下划线、连字符（它会出现在 URL 里）");
  if (!m.display_name.trim()) errs.push("显示名称不能为空（员工在聊天页看到的就是它）");
  if (!m.upstream.model.trim()) errs.push("上游模型不能为空");
  else if (!m.upstream.model.includes("/"))
    errs.push(
      `上游模型要带 provider 前缀，如 openai/${m.upstream.model} —— 不带的话 LiteLLM 不知道走哪家`,
    );
  // ⚠ 这一格填的是**变量名**, 不是 key 本身。
  // 合法环境变量名就是 [A-Za-z_][A-Za-z0-9_]*, 而真 key 基本都含 `-` 或小写
  // (sk-xxx / AIza… / 长 base64), 所以这一条正好挡住"把真 key 粘进来"——
  // 粘进去的后果是它明文写进数据库, 也就进 pg_dump 和备份。
  // 后端 _check_api_key_env 是真正兜底的那道 (前端能被绕过), 这里是即时反馈。
  //
  // ── 8/1: 这条规则只对**老形态**成立 ──────────────────────────────
  //
  // 选了供应商之后, 端点和 key 都归供应商管, 模型这一层没有 api_key_env,
  // 表单里那一格也**不再渲染** (ModelForm.tsx 里 `provider ? null : (...)`)。
  // 而这里照旧要求它非空, 于是每一个迁移过的模型点保存都被拦下,
  // 报的还是「API Key 环境变量名不能为空」—— 指着一格页面上根本没有的东西。
  //
  // 更早一步的问题是它连拦都拦不出声: 老形态的键在新形态里是**缺失**而不是
  // 空串, `.trim()` 直接抛 TypeError, 异常被 `void save()` 吞掉,
  // 表现是点保存毫无反应。所以下面既要判空也要分形态。
  const keyEnv = (m.upstream.api_key_env ?? "").trim();
  if (!m.upstream.provider) {
    if (!keyEnv) errs.push("API Key 环境变量名不能为空（这里填变量名，不是 key 本身）");
    else if (!isEnvName(keyEnv))
      errs.push(
        "「API Key 环境变量名」填的是变量名不是 key —— 只能用字母、数字、下划线，" +
          "不能以数字开头，例如 DASHSCOPE_API_KEY。key 本身请让 IT 放到服务器的 .env 里，" +
          "它不进数据库，也就不会出现在备份里。",
      );
  } else if (keyEnv && !isEnvName(keyEnv)) {
    // 新形态正常不带这个键。带了 (手工 PUT / 老数据残留) 仍然不能是真 key ——
    // 防"把 key 粘进来"这条跟形态无关, 明文入库的后果一样。
    errs.push(
      `这个模型已经绑定供应商「${m.upstream.provider}」，key 由供应商管；` +
        `而它的 api_key_env 里是一个不像变量名的值 —— key 本身不能进配置。`,
    );
  }
  if (m.fallback?.chain?.length && !m.fallback.on_errors?.length)
    errs.push("失败切换：加了备用模型，但「什么情况下换」一个都没勾");
  if (m.context_window != null && m.context_window <= 0)
    errs.push("上下文窗口要是正数");
  if (m.max_output_tokens != null && m.max_output_tokens <= 0)
    errs.push("单次输出上限要是正数");
  if (m.price_per_1k_tokens != null && m.price_per_1k_tokens < 0)
    errs.push("输入单价不能是负数");
  if (m.price_output_per_1k != null && m.price_output_per_1k < 0)
    errs.push("输出单价不能是负数");
  if (m.price_cache_read_per_1k != null && m.price_cache_read_per_1k < 0)
    errs.push("缓存命中单价不能是负数");
  if (m.price_per_unit != null && m.price_per_unit < 0) errs.push("单价不能是负数");
  if (isMediaMode(m.mode) && m.media) {
    const md = m.media;
    for (const [k, label] of [
      ["min_duration", "最短时长"],
      ["max_duration", "最长时长"],
      ["default_duration", "默认时长"],
      ["max_input_images", "最多原图张数"],
    ] as const) {
      const v = md[k];
      if (v != null && (!Number.isInteger(v) || v < 1)) errs.push(`${label}要是正整数`);
    }
    if (md.min_duration != null && md.max_duration != null && md.min_duration > md.max_duration)
      errs.push("最短时长不能大于最长时长");
  }
  // 填错颜色的后果是**静默的**: 图表拿到非法颜色会退回浏览器默认 (通常是黑),
  // 于是这个模型在图表里跟别的黑色模型混在一起, 而没有任何报错。
  if (m.color && !isHexColor(m.color))
    errs.push(`图表颜色要是 #RRGGBB 形式（现在是 ${m.color}）—— 填错的话图表里认不出这个模型`);
  // 圆点是单个 emoji。emoji 可能由多个码点组成 (肤色/ZWJ), 所以按码点数判
  // 而不是 .length —— "🟣".length 是 2。
  if (m.dot_emoji && [...m.dot_emoji].length > 2)
    errs.push("列表圆点只能填一个符号");
  if (
    m.context_window != null &&
    m.max_output_tokens != null &&
    m.max_output_tokens > m.context_window
  )
    errs.push("单次输出上限不该大于上下文窗口");
  return errs;
}
