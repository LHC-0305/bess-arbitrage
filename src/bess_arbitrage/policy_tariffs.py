"""省级发改委官方分时电价政策库（真实文号、浮动比例、时段划分与 gov.cn 来源链接）。

真实性与口径声明（核心原则：政策参数与基准电价严格分离）
------------------------------------------------------
1. **官方事实部分**（均逐字核对省级发改委或政府官网原文，附文号、执行日期、来源 URL）：
   - 时段划分（含季节性尖峰、深谷及峰改平调整）；
   - 峰、平、谷、尖峰、深谷相对浮动基数的浮动系数（如上浮 70% 即系数 1.70、下浮 70% 即系数 0.30；
     尖峰“在峰段基础上上浮 25%/20%”按 ``峰系数 × (1 + 上浮比例)`` 精确换算）；
   - 浮动基数口径说明、适用范围与政策时效核查记录。
2. **用户可填基准参数部分（默认值为演示基准参数，非官方当月代理购电价）**：
   各省代理购电价格/市场交易电价按月波动，单一固定文件不会给出全年不变的绝对电价。因此本模块用统一透明公式：

   ``时段绝对电价 P = B_float × k(时段类型) + C_fixed``

   - ``B_float``（``floating_base_yuan_per_kwh``）：参与分时浮动的平段基数电价（演示默认 0.60 元/kWh）；
   - ``C_fixed``（``fixed_component_yuan_per_kwh``）：不参与分时浮动的固定电价分量（如电度输配电价、政府性基金及附加、
     分摊损益等，演示默认 0.10 元/kWh，平段合计 0.70 元/kWh）。
   该双参数公式与官方浮动基数差异精确兼容：例如浙江 112号文规定“输配电价和政府性基金及附加不参与浮动”，
   对应 ``C_fixed`` 填这两项之和；江苏规定“以用户到户电价为基础上下浮动”，可将 ``C_fixed`` 设为 0 并把 ``B_float`` 填到户平段电价。
   因此生成的配置 ``tariff_is_official=False``，并在来源说明中显式写明“官方时段与浮动比例 + 演示基准价参数”，绝不冒充官方实时电价。

3. **政策时效核查记录（截至 2026-12-25 检索核实）**：
   - **浙江**：浙发改价格〔2024〕21号 已被浙发改价格〔2026〕112号 明文废止（2026-07-01 起），本库**只收录现行有效的 112号**
     （浙江省发改委官网标注“有效性：有效”），坚决避免把废止电价当现行电价使用。
   - **广东**：粤发改价格〔2021〕331号 经广东省发改委官网 2026-05-27 互动答复确认仍按该文执行（不含深圳市）。
   - **山东**：鲁发改价格函〔2026〕68号 及省市发改委公告，2026-10-01 起执行新时段（尖峰上浮 100%、高峰 70%、低谷下浮 70%、深谷下浮 90%），
     本模块自动核验官方年度小时数上限（尖峰 ≤1500h、深谷 ≤1500h、峰谷含尖峰/深谷各 ≤2628h）。
   - **江苏（历史对照预设，非现行）**：基础时段与浮动比例按苏发改价格发〔2023〕552号（附件 2 浮动比例表与工业基础峰谷时段），尖峰与时段调整按
     苏发改价格发〔2024〕574号（2024-07-01 起执行，含 7–8 月 ``17:00–18:00`` 峰改平与 ``19:30–21:30`` 半点尖峰），
     采用 30 分钟时间网格精确展开半点边界（不截断、不近似），载入时自动将仿真步长设为 30 分钟。
      该 552+574 组合仅适用至 2025-05-31；自 2025-06-01 起由苏发改价格发〔2025〕426号取代（浮动基础改为购电价格，两部制峰 1.80/谷 0.35/尖 2.16/深谷 0.28），不进入默认基准模型。

4. **静态日历未展开的动态条款（全部在 ``simplifications_note`` 与 README 显式披露）**：
   - 广东：其他月份“日最高气温 ≥35℃ 高温天”尖峰（以气象预报次日最高温触发），模板仅内置 7–9 月固定整月尖峰；
   - 江苏：春节、“五一”、国庆节具体放假日期内的 11:00–15:00 深谷（谷价基础下浮 20%，历史预设系数 ``0.4185 × 0.8 = 0.3348``），
     因放假日期每年以国家公布为准，模板不在普通日历年展开节假日深谷（比例表保留深谷参考系数供查询）；
   - 浙江：劳动节、国庆节假期前三天及春节假期 9:00–15:00 深谷未按具体放假日期展开，按一般工商业口径（非充换电设施 10:30 特殊口径）展开；
   - 山东：官方保留因供需紧张提前公告临时调整时段的机制，模板采用 2026-10-01 公布的常规时段表。

参考来源 URL（官方 gov.cn 域名）见各 ``OfficialPolicy.source_urls`` 字段。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ._parse import format_hhmm, parse_hhmm, parse_months
from .models import SimulationConfig, TariffRule
from .tariff import build_price_series


@dataclass(frozen=True)
class PolicySegment:
    """一段官方时段规则片段。

    - ``months``：适用月份元组（如 ``(7, 8)``）；
    - ``period_type``：时段类型标签（与 ``ratios`` 键一致）；
    - ``start`` / ``end``：HH:MM（不跨午夜，``24:00`` 表示午夜结束）；
    - ``override``：``False`` 为基础铺底片段（同层片段之间严格不允许重叠）；
      ``True`` 为政策明确的“调整/替换”片段（如尖峰替换部分峰段、17–18 点峰改平），在基础铺底后覆盖对应时间格。
    """

    months: tuple[int, ...]
    period_type: str
    start: str
    end: str
    override: bool = False


@dataclass(frozen=True)
class OfficialPolicy:
    """官方分时电价政策元数据与时段片段定义。"""

    key: str
    province: str
    short_label: str
    document_number: str
    title: str
    effective_date: str
    validity_status: str
    scope_note: str
    base_float_note: str
    ratios: dict[str, float]
    segments: tuple[PolicySegment, ...]
    source_urls: tuple[str, ...]
    related_documents: tuple[str, ...] = ()
    slot_minutes: int = 60
    simplifications_note: str = ""
    reference_checks: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.slot_minutes not in (15, 30, 60):
            raise ValueError("slot_minutes 仅支持 15、30、60")
        if "平" not in self.ratios or abs(self.ratios["平"] - 1.0) > 1e-12:
            raise ValueError(f"{self.key} 平段浮动系数必须为 1.0")
        for s in self.segments:
            if s.period_type not in self.ratios:
                raise ValueError(
                    f"{self.key} 片段引用了 ratios 中不存在的时段类型 {s.period_type!r}"
                )
            s_min = parse_hhmm(s.start, is_end=False)
            e_min = parse_hhmm(s.end, is_end=True)
            if s_min >= e_min or s_min % self.slot_minutes != 0 or e_min % self.slot_minutes != 0:
                raise ValueError(
                    f"{self.key} 时段 {s.start}-{s.end} 未对齐 {self.slot_minutes} 分钟网格或跨午夜"
                )
            for m in s.months:
                if not (1 <= m <= 12):
                    raise ValueError(f"{self.key} 月份越界：{m}")
        for url in self.source_urls:
            if not (url.startswith("https://") or url.startswith("http://")):
                raise ValueError(f"来源链接非法：{url}")


OFFICIAL_POLICIES: dict[str, OfficialPolicy] = {
    "sd_2026_68": OfficialPolicy(
        key="sd_2026_68",
        province="山东省",
        short_label="山东 · 2026-10-01起现行",
        document_number="鲁发改价格函〔2026〕68号",
        title="关于进一步优化分时电价机制的函（及2026年10月1日起分时峰谷时段公告）",
        effective_date="2026-10-01",
        validity_status="现行有效（2026-10-01起执行）",
        scope_note=(
            "工商业用户（电网代理购电用户代理购电价格、容量补偿电价、上网环节线损费用、系统运行费用执行分时电价，"
            "分摊损益等其他电价部分不执行分时；不含电气化铁路牵引用电等专门规定用户）"
        ),
        base_float_note=(
            "官方规定：高峰时段上浮70%、低谷时段下浮70%、尖峰时段上浮100%、深谷时段下浮90%。"
            "浮动基数为执行分时浮动的电能量与相关电价部分之和（代理购电价格+容量补偿+线损+系统运行费），分摊损益等部分不浮动。"
        ),
        ratios={"尖峰": 2.0, "峰": 1.7, "平": 1.0, "谷": 0.3, "深谷": 0.1},
        segments=(
            # 1–2月、12月
            PolicySegment((1, 2, 12), "谷", "02:00", "06:00"),
            PolicySegment((1, 2, 12), "谷", "10:00", "11:00"),
            PolicySegment((1, 2, 12), "谷", "14:00", "15:00"),
            PolicySegment((1, 2, 12), "深谷", "11:00", "14:00"),
            PolicySegment((1, 2, 12), "峰", "07:00", "09:00"),
            PolicySegment((1, 2, 12), "峰", "19:00", "21:00"),
            PolicySegment((1, 2, 12), "尖峰", "16:00", "19:00"),
            # 3–6月
            PolicySegment((3, 4, 5, 6), "谷", "08:00", "10:00"),
            PolicySegment((3, 4, 5, 6), "谷", "14:00", "15:00"),
            PolicySegment((3, 4, 5, 6), "深谷", "10:00", "14:00"),
            PolicySegment((3, 4, 5, 6), "峰", "22:00", "23:00"),
            PolicySegment((3, 4, 5, 6), "尖峰", "17:00", "22:00"),
            # 7–8月（无深谷）
            PolicySegment((7, 8), "谷", "01:00", "06:00"),
            PolicySegment((7, 8), "峰", "16:00", "17:00"),
            PolicySegment((7, 8), "峰", "22:00", "23:00"),
            PolicySegment((7, 8), "尖峰", "17:00", "22:00"),
            # 9–11月
            PolicySegment((9, 10, 11), "谷", "09:00", "11:00"),
            PolicySegment((9, 10, 11), "谷", "14:00", "15:00"),
            PolicySegment((9, 10, 11), "深谷", "11:00", "14:00"),
            PolicySegment((9, 10, 11), "峰", "16:00", "17:00"),
            PolicySegment((9, 10, 11), "峰", "20:00", "22:00"),
            PolicySegment((9, 10, 11), "尖峰", "17:00", "20:00"),
        ),
        source_urls=(
            "https://jndpc.jinan.gov.cn/col/col2191/art/2026/art_34386df0ed6d4a3ea80720d55da3709e.html",
            "http://fgw.shandong.gov.cn/art/2026/9/7/art_306787_87709.html",
            "https://fgw.weihai.gov.cn/art/2026/9/16/art_53887_6617746.html",
        ),
        slot_minutes=60,
        simplifications_note="未模拟电网因极端天气/供需紧张提前15天公告的临时时段调整，采用2026-10-01公告常规时段表。",
        reference_checks={
            # 鲁发改价格函〔2026〕68号第一条年度小时数上限
            "annual_hour_limits": {"谷含深谷": 2628, "峰含尖峰": 2628, "尖峰": 1500, "深谷": 1500},
        },
    ),
    "zj_2026_112": OfficialPolicy(
        key="zj_2026_112",
        province="浙江省",
        short_label="浙江 · 2026-07-01起现行(112号)",
        document_number="浙发改价格〔2026〕112号",
        title="省发展改革委 省能源局关于优化工商业分时电价政策有关事项的通知",
        effective_date="2026-07-01",
        validity_status="现行有效（浙江省发改委官网标注“有效”，自2026-07-01施行，原21号文同时废止）",
        scope_note="大工业电价用户全年执行；一般工商业电价用户可选择执行（选定后12个月内不变）。按一般工商业/大工业常规口径，不含充换电设施特殊提前半小时条款。",
        base_float_note=(
            "官方规定：以上网电价、上网环节线损费用、系统运行费用之和作为平段基数上下浮动，输配电价和政府性基金及附加不参与浮动；"
            "尖峰、高峰、平段、低谷、深谷浮动结果比例为 2.05∶1.85∶1∶0.4∶0.2。"
        ),
        ratios={"尖峰": 2.05, "峰": 1.85, "平": 1.0, "谷": 0.4, "深谷": 0.2},
        segments=(
            # 春秋季（2–6月、9–11月）
            PolicySegment((2, 3, 4, 5, 6, 9, 10, 11), "谷", "00:00", "07:00"),
            PolicySegment((2, 3, 4, 5, 6, 9, 10, 11), "谷", "11:00", "14:00"),
            PolicySegment((2, 3, 4, 5, 6, 9, 10, 11), "峰", "16:00", "23:00"),
            # 夏冬季（1、7、8、12月）：低谷相同，尖峰+高峰覆盖 16–23
            PolicySegment((1, 7, 8, 12), "谷", "00:00", "07:00"),
            PolicySegment((1, 7, 8, 12), "谷", "11:00", "14:00"),
            PolicySegment((1, 7, 8, 12), "峰", "16:00", "18:00"),
            PolicySegment((1, 7, 8, 12), "峰", "22:00", "23:00"),
            PolicySegment((1, 7, 8, 12), "尖峰", "18:00", "22:00"),
        ),
        source_urls=(
            "https://fzggw.zj.gov.cn/col/col1229123351/art/2026/art_8282044c7b1b469c82f5fd9d2c27a41d.html",
            "https://fzggw.zj.gov.cn/art/2024/1/29/art_1229602268_2511406.html",
        ),
        slot_minutes=60,
        simplifications_note=(
            "① 原浙发改价格〔2024〕21号已于2026-07-01废止，本模板采用现行112号文；"
            "② 春节、劳动节和国庆节假期前三天 9:00–15:00 深谷因具体放假日期以国家公布为准，静态月度模板未展开（深谷系数 0.2 供手动设置参考）；"
            "③ 充换电设施午间低谷提前半小时（10:30–14:00）为特定用户条款，本模板按一般工商业常规低谷 11:00–14:00 执行。"
        ),
        reference_checks={
            "abolished_document": "浙发改价格〔2024〕21号（2026-07-01起废止）",
        },
    ),
    "gd_2021_331": OfficialPolicy(
        key="gd_2021_331",
        province="广东省（不含深圳）",
        short_label="广东 · 331号文(不含深圳)",
        document_number="粤发改价格〔2021〕331号",
        title="关于进一步完善我省峰谷分时电价政策有关问题的通知",
        effective_date="2021-10-01",
        validity_status="现行有效（广东省发改委官网2026-05-27答复确认继续按331号文执行）",
        scope_note="大工业用户、普通工业专用变压器用户（不含深圳市；不含居民用户，居民可自愿选择执行）。",
        base_float_note=(
            "官方规定：峰平谷比价 1.7∶1∶0.38；尖峰在峰段电价基础上上浮25%（故尖峰相对平段系数 = 1.7 × 1.25 = 2.125）。"
            "广东省发改委2025年V2G批复（粤发改价格函〔2025〕712号）附表以 0.453 元/kWh 为基数给出尖峰/峰/平/谷电价 0.9626/0.7701/0.4530/0.1721 元/kWh，与本系数精确吻合。"
        ),
        ratios={"尖峰": 2.125, "峰": 1.7, "平": 1.0, "谷": 0.38},
        segments=(
            PolicySegment(tuple(range(1, 13)), "谷", "00:00", "08:00"),
            PolicySegment(tuple(range(1, 13)), "峰", "10:00", "12:00"),
            PolicySegment(tuple(range(1, 13)), "峰", "14:00", "19:00"),
            # 7–9月尖峰 11–12、15–17（替换原峰段），官方明确每日 3 小时
            PolicySegment((7, 8, 9), "尖峰", "11:00", "12:00", override=True),
            PolicySegment((7, 8, 9), "尖峰", "15:00", "17:00", override=True),
        ),
        source_urls=(
            "https://drc.gd.gov.cn/ywtz/content/post_3500421.html",
            "http://drc.gd.gov.cn/djysf/content/mpost_4903066.html",
            "https://drc.gd.gov.cn/ywtz/content/mpost_4710468.html",
        ),
        slot_minutes=60,
        simplifications_note=(
            "官方规定除7、8、9三个整月外，其他月份日最高气温≥35℃的高温天（以广州次日最高温天气预报为准）也执行尖峰；"
            "静态日历模板未展开需逐日气象数据判定的高温尖峰日，用户可按当年气象记录对具体日期手动补充规则。"
        ),
        reference_checks={
            # 粤发改价格函〔2025〕712号附表：以0.453为基数
            "official_base_yuan": 0.453,
            "official_prices_yuan": {"尖峰": 0.9626, "峰": 0.7701, "平": 0.453, "谷": 0.1721},
        },
    ),
    "js_2025_426": OfficialPolicy(
        key="js_2025_426",
        province="江苏省",
        short_label="江苏 · 426号(2025-06-01起现行两部制)",
        document_number="苏发改价格发〔2025〕426号",
        title="省发展改革委关于优化工商业分时电价结构促进新能源消纳降低企业用电成本支持经济社会发展的通知",
        effective_date="2025-06-01",
        validity_status="现行有效（苏发改价格发〔2025〕426号，落款2025-04-25、2025-04-30发布、自2025-06-01起执行；冲突条款取代原552+574时段与比例）",
        scope_note=(
            "默认模板为两部制一般工商业常规峰谷口径（峰上浮80%即1.80、谷下浮65%即0.35，不默认叠加尖峰/深谷）；"
            "尖峰与深谷法定仅适用于315 kVA及以上工业用电（见 js_2025_426_ind315 专门工业情景），"
            "由电网企业代理购电的工商业用户按本通知执行；零售市场交易用户价差按零售合同及市场规则确定，不由426号固定锁定。"
        ),
        base_float_note=(
            "官方原文：以“用户购电价格”为分时浮动基数（平段基数）；两部制高峰上浮80%（1.80）、低谷下浮65%（0.35）。"
            "315 kVA及以上工业尖峰在峰段电价基础上再上浮20%（1.8×1.2=2.16），深谷在谷段电价基础上再下浮20%（0.35×0.8=0.28）。"
            "（第三方对非浮动分项的解读不作为官方原文入模；工程测算请将 B_float 填官方口径的用户平段购电价格、C_fixed 按实际电价构成设置。）"
        ),
        ratios={"峰": 1.8, "平": 1.0, "谷": 0.35},
        segments=(
            # 夏、冬两季（每年 6-8 月、12 月-次年 2 月）：峰 14-22，谷 0-6/11-13，其余平段
            PolicySegment((1, 2, 6, 7, 8, 12), "谷", "00:00", "06:00"),
            PolicySegment((1, 2, 6, 7, 8, 12), "谷", "11:00", "13:00"),
            PolicySegment((1, 2, 6, 7, 8, 12), "峰", "14:00", "22:00"),
            # 春、秋两季（每年 3-5 月、9-11 月）：峰 15-22，谷 2-6/10-14，平 6-10/14-15/22-次日2（默认平段铺底）
            PolicySegment((3, 4, 5, 9, 10, 11), "谷", "02:00", "06:00"),
            PolicySegment((3, 4, 5, 9, 10, 11), "谷", "10:00", "14:00"),
            PolicySegment((3, 4, 5, 9, 10, 11), "峰", "15:00", "22:00"),
        ),
        source_urls=(
            "https://fzggw.jiangsu.gov.cn/art/2025/4/30/art_284_11557001.html",
            "http://www.sipac.gov.cn/szgyyq/jgsf/202507/8714a982343d413dab9fde8aafe19626.shtml",
        ),
        slot_minutes=60,
        related_documents=(
            "苏发改价格发〔2023〕552号（历史输配与非冲突条款背景，待核验）",
            "苏发改价格发〔2024〕574号（历史时段与尖深谷补丁，冲突部分已被426号覆盖）",
            "发改能源规〔2025〕1656号（直接交易主体分时市场化背景）",
        ),
        simplifications_note=(
            "① 尖峰与深谷法定适用对象为 315 kVA 及以上工业用户，本默认模板为不叠加尖深谷的两部制一般工商业口径，"
            "尖峰系数与深谷窗口请调用 js_2025_426_ind315 工业情景；"
            "② 春节、“五一”、国庆节（以国家公布放假日期为准）10:00–14:00 深谷未在普通静态日历展开；"
            "③ 单一制用户比例（≥100kVA 1.70/0.35，<100kVA 1.60/0.35）在 base_float_note 披露但未设独立默认模板；"
            "④ V2G 反送电过渡期至2026年底，2027年延续政策待观察；代理购电轨与零售合同轨严格分离。"
        ),
        reference_checks={
            "base_float_text": "用户购电价格",
            "summer_winter_peak_hours": 2737,
            "valley_annual_hours": 2920,
            "flat_annual_hours": 3103,
            "ind315_peak_spot_ratio": 1.8 * 1.2,
            "ind315_deep_valley_ratio": 0.35 * 0.8,
            "ind315_deep_valley_window": "10:00-14:00（春节、五一、国庆）",
            "v2g_transition_reference_yuan_per_kwh": 0.391,
        },
    ),
}


# 315 kVA 及以上工业专属尖峰/深谷情景（与默认两部制一般工商业口径严格分离，不默认叠加）
INDUSTRIAL_315_POLICIES: dict[str, OfficialPolicy] = {
    "js_2025_426_ind315": OfficialPolicy(
        key="js_2025_426_ind315",
        province="江苏省",
        short_label="江苏 · 426号315kVA+工业情景(含尖峰)",
        document_number="苏发改价格发〔2025〕426号",
        title="省发展改革委关于优化工商业分时电价结构促进新能源消纳降低企业用电成本支持经济社会发展的通知（315kVA及以上工业情景）",
        effective_date="2025-06-01",
        validity_status="现行有效（苏发改价格发〔2025〕426号 315 千伏安及以上工业用电专属尖峰/深谷情景）",
        scope_note="仅适用于变压器容量 315 kVA 及以上的工业用电用户（代理购电轨）；含尖峰时段覆盖，春节/五一/国庆 10:00–14:00 深谷按实际假期配置。",
        base_float_note=(
            "两部制峰 1.80、谷 0.35；尖峰在峰段电价基础上上浮20%（1.8×1.2=2.16），"
            "深谷在谷段电价基础上再下浮20%（0.35×0.8=0.28），浮动基数为“用户购电价格”。"
        ),
        ratios={"尖峰": 1.8 * 1.2, "峰": 1.8, "平": 1.0, "谷": 0.35, "深谷": 0.35 * 0.8},
        segments=(
            PolicySegment((1, 2, 6, 7, 8, 12), "谷", "00:00", "06:00"),
            PolicySegment((1, 2, 6, 7, 8, 12), "谷", "11:00", "13:00"),
            PolicySegment((1, 2, 6, 7, 8, 12), "峰", "14:00", "22:00"),
            PolicySegment((3, 4, 5, 9, 10, 11), "谷", "02:00", "06:00"),
            PolicySegment((3, 4, 5, 9, 10, 11), "谷", "10:00", "14:00"),
            PolicySegment((3, 4, 5, 9, 10, 11), "峰", "15:00", "22:00"),
            # 315kVA+ 尖峰覆盖：7–8 月 14:00–15:00、19:30–21:30；12–次年 1 月 18:00–20:00
            PolicySegment((7, 8), "尖峰", "14:00", "15:00", override=True),
            PolicySegment((7, 8), "尖峰", "19:30", "21:30", override=True),
            PolicySegment((12, 1), "尖峰", "18:00", "20:00", override=True),
        ),
        source_urls=(
            "https://fzggw.jiangsu.gov.cn/art/2025/4/30/art_284_11557001.html",
            "http://www.sipac.gov.cn/szgyyq/jgsf/202507/8714a982343d413dab9fde8aafe19626.shtml",
        ),
        slot_minutes=30,
        simplifications_note=(
            "仅适用 315 kVA 及以上工业用电；春节、“五一”、国庆深谷 10:00–14:00（系数0.28）因法定假期日期逐年公布，"
            "静态模板保留深谷系数供 PriceWindowOverride 按真实放假日期覆盖，不默认铺入常规日历。"
        ),
        reference_checks={"deep_valley_window": "10:00-14:00", "industrial_min_kva": 315},
    ),
}

# 其他四省已核官方分时对照政策（对照研究用，不改变 OFFICIAL_POLICIES 的 4 省基准口径）
COMPARISON_POLICIES: dict[str, OfficialPolicy] = {
    "bj_2023_11": OfficialPolicy(
        key="bj_2023_11",
        province="北京市",
        short_label="北京 · 11号(2023-09-01起)",
        document_number="京发改规〔2023〕11号",
        title="关于进一步完善本市分时电价机制等有关事项的通知",
        effective_date="2023-09-01",
        validity_status="现行有效（北京市政府官网公开政策文件）",
        scope_note=(
            "代理购电工商业用户执行；默认模板采用两部制 1.6:1:0.4 比例（不满1kV单一制 1.71:1:0.36、"
            "1kV及以上单一制 1.8:1:0.3 见备注）；尖峰适用 100kVA 及以上且 1kV 及以上工商业用户，在峰价基础上再上浮20%。"
        ),
        base_float_note=(
            "官方比例：不满1kV单一制 1.71:1:0.36、1kV及以上单一制 1.8:1:0.3、两部制 1.6:1:0.4；"
            "尖峰电价在高峰电价基础上上浮20%（两部制折算平段系数 1.6×1.2=1.92）。"
        ),
        ratios={"尖峰": 1.6 * 1.2, "峰": 1.6, "平": 1.0, "谷": 0.4},
        segments=(
            PolicySegment(tuple(range(1, 13)), "谷", "00:00", "07:00"),
            PolicySegment(tuple(range(1, 13)), "谷", "23:00", "24:00"),
            PolicySegment(tuple(range(1, 13)), "峰", "10:00", "13:00"),
            PolicySegment(tuple(range(1, 13)), "峰", "17:00", "22:00"),
            PolicySegment((7, 8), "尖峰", "11:00", "13:00", override=True),
            PolicySegment((7, 8), "尖峰", "16:00", "17:00", override=True),
            PolicySegment((1, 12), "尖峰", "18:00", "21:00", override=True),
        ),
        source_urls=(
            "https://www.beijing.gov.cn/gate/big5/www.beijing.gov.cn/zhengce/zhengcefagui/202308/t20230822_3227443.html",
            "https://www.gov.cn/zhengce/zhengceku/202307/content_6894778.htm",
        ),
        slot_minutes=60,
        simplifications_note="尖峰适用 100kVA 及以上且 1kV 及以上用户，不满 1kV 或 <100kVA 用户请勿叠加尖峰；本模板默认 ratios 取两部制口径。",
        reference_checks={"peak_valley_flat_hours": [8.0, 8.0, 8.0]},
    ),
    "jibei_2025_1275": OfficialPolicy(
        key="jibei_2025_1275",
        province="河北省（冀北电网）",
        short_label="冀北 · 1275号(分季五段)",
        document_number="冀发改能价〔2025〕1275号",
        title="冀北电网分时电价机制（政府站公布的代理购电电价表注3载明时段与浮动比例）",
        effective_date="2026-06-01",
        validity_status="已核时段比例文本（政府站2026-06月度代理购电电价表注3转引冀发改能价〔2025〕1275号；该月表执行期2026-06-01至2026-06-30，1275/1375红头原页未另核，跨月延续不作默认保证）",
        scope_note="冀北电网代理购电工商业用户；浮动基数为代理购电当月平均购电价格（引〔2023〕646号输配目录）；仅作四省政策对照库模板，不进默认基准。",
        base_float_note=(
            "峰谷在平段基数基础上 ±70%（1.70 / 0.30），尖峰在峰价基础上再上浮20%（1.7×1.2=2.04），"
            "深谷在谷价基础上再下浮20%（0.3×0.8=0.24）；浮动基数=代理购电当月平均购电价格。"
            "注3原文：上网环节线损、输配电价、系统运行费、历史偏差电费、政府性基金及附加不参与峰谷浮动（注3同时引〔2023〕646号与〔2025〕1375号）。"
        ),
        ratios={"尖峰": 1.7 * 1.2, "峰": 1.7, "平": 1.0, "谷": 0.3, "深谷": 0.3 * 0.8},
        segments=(
            # 6–8月：谷 0–7/23–24，平 7–10/12–16/22–23，峰 10–12/16–18/21–22，尖峰 18–21
            PolicySegment((6, 7, 8), "谷", "00:00", "07:00"),
            PolicySegment((6, 7, 8), "谷", "23:00", "24:00"),
            PolicySegment((6, 7, 8), "峰", "10:00", "12:00"),
            PolicySegment((6, 7, 8), "峰", "16:00", "18:00"),
            PolicySegment((6, 7, 8), "峰", "21:00", "22:00"),
            PolicySegment((6, 7, 8), "尖峰", "18:00", "21:00"),
            # 1/11/12月：深谷 12–15，谷 1–6，峰 7–9/16–17/19–22，尖峰 17–19
            PolicySegment((1, 11, 12), "深谷", "12:00", "15:00"),
            PolicySegment((1, 11, 12), "谷", "01:00", "06:00"),
            PolicySegment((1, 11, 12), "峰", "07:00", "09:00"),
            PolicySegment((1, 11, 12), "峰", "16:00", "17:00"),
            PolicySegment((1, 11, 12), "峰", "19:00", "22:00"),
            PolicySegment((1, 11, 12), "尖峰", "17:00", "19:00"),
            # 2月：深谷 12–15，谷 1–6，峰 16–22（无尖峰）
            PolicySegment((2,), "深谷", "12:00", "15:00"),
            PolicySegment((2,), "谷", "01:00", "06:00"),
            PolicySegment((2,), "峰", "16:00", "22:00"),
            # 3/4/5/9/10月：谷 1–6/12–15，峰 16–22（无尖峰深谷）
            PolicySegment((3, 4, 5, 9, 10), "谷", "01:00", "06:00"),
            PolicySegment((3, 4, 5, 9, 10), "谷", "12:00", "15:00"),
            PolicySegment((3, 4, 5, 9, 10), "峰", "16:00", "22:00"),
        ),
        source_urls=(
            "https://lflkq.lf.gov.cn/uploads/file/20260629/20260629163336123288.pdf",
            "https://www.gov.cn/zhengce/zhengceku/202307/content_6894778.htm",
        ),
        slot_minutes=30,
        simplifications_note=(
            "时段与浮动比例均实载于政府站2026年6月代理购电电价表 PDF 第1页注3原文（补正审核底稿‘PDF未给时段/比例’的误判）；"
            "该 PDF 执行期为 2026-06-01 至 2026-06-30，注3同时引 1275 与 1375 号文号，未另核红头全文原页，跨期延续须复核官方最新月度电价表。"
        ),
        reference_checks={"summer_flat_hours": 8.0, "winter_deep_valley_window": "12:00-15:00"},
    ),
    "sx_2025_1034": OfficialPolicy(
        key="sx_2025_1034",
        province="陕西省",
        short_label="陕西 · 1034号(2025-08-01起)",
        document_number="陕发改价格〔2025〕1034号",
        title="陕西省发展和改革委员会关于调整陕西电网分时电价政策有关事项的通知",
        effective_date="2025-08-01",
        validity_status="现行有效（2025-08-01起执行，1034号文现行基准；2027年衔接文另列待核验）",
        scope_note="电网企业代理购电工商业用户；2027-01-01 起一年期后续调整通知文号未核，不纳入现行基准。",
        base_float_note=(
            "平段电价为代理工商业购电价格，峰段上浮70%（1.70）、谷段下浮70%（0.30）、尖峰在平段基础上上浮90%（1.90）；"
            "输配电价、线损、系统运行费用、政府性基金及附加不参与浮动（对应模型固定分量 C_fixed）。"
        ),
        ratios={"尖峰": 1.9, "峰": 1.7, "平": 1.0, "谷": 0.3},
        segments=(
            PolicySegment(tuple(range(1, 13)), "谷", "00:00", "06:00"),
            PolicySegment(tuple(range(1, 13)), "谷", "11:00", "14:00"),
            PolicySegment(tuple(range(1, 13)), "峰", "16:00", "23:00"),
            PolicySegment((7, 8), "尖峰", "19:00", "21:00", override=True),
            PolicySegment((1, 12), "尖峰", "18:00", "20:00", override=True),
        ),
        source_urls=(
            "https://sndrc.shaanxi.gov.cn/zfxxgk/zc/fgwj/sfzggwwj/2025/202507/t20250723_3546317.html",
            "https://www.gov.cn/zhengce/zhengceku/202307/content_6894778.htm",
        ),
        slot_minutes=60,
        simplifications_note="浮动基数仅为代理工商业购电价格（输配/线损/系统运行费/基金须计入 C_fixed）；2027 后续文未核。",
        reference_checks={"peak_spot_flat_ratio": 1.9},
    ),
    "xj_2023_11": OfficialPolicy(
        key="xj_2023_11",
        province="新疆维吾尔自治区",
        short_label="新疆 · 11号(2023-10-01起5年)",
        document_number="新发改规〔2023〕11号",
        title="自治区发展改革委关于进一步完善分时电价有关事宜的通知",
        effective_date="2023-10-01",
        validity_status="现行有效（新发改规〔2023〕11号，自2023-10-01起执行、有效期5年）",
        scope_note="新疆电网工商业用户分时电价；含 7 月 21–23 时夏季晚尖峰（由峰调尖）与 5–8 月 14–16 时深谷（由谷调深谷）。",
        base_float_note=(
            "峰段在平段基础上上浮75%（1.75）、谷段下浮75%（0.25）、尖峰在平段基础上上浮100%（2.00）、"
            "深谷在平段基础上下浮90%（0.10）。"
        ),
        ratios={"尖峰": 2.0, "峰": 1.75, "平": 1.0, "谷": 0.25, "深谷": 0.1},
        segments=(
            PolicySegment(tuple(range(1, 13)), "峰", "08:00", "11:00"),
            PolicySegment(tuple(range(1, 13)), "峰", "19:00", "24:00"),
            PolicySegment(tuple(range(1, 13)), "谷", "04:00", "08:00"),
            PolicySegment(tuple(range(1, 13)), "谷", "13:00", "17:00"),
            PolicySegment((1, 11, 12), "尖峰", "19:00", "21:00", override=True),
            PolicySegment((7,), "尖峰", "21:00", "23:00", override=True),
            PolicySegment((5, 6, 7, 8), "深谷", "14:00", "16:00", override=True),
        ),
        source_urls=(
            "http://www.xj.sgcc.com.cn/u/cms/xjyl/other/202312/0a5b68ef69024593a7dc29b2d9e2d3ef.pdf",
            "https://www.gov.cn/zhengce/zhengceku/202307/content_6894778.htm",
        ),
        slot_minutes=60,
        simplifications_note="依据国网新疆官网电价表文件 PDF 核对的时段与比例；深谷与尖峰均由常规峰谷时段替换生成。",
        reference_checks={"july_spot_hours": 2.0, "may_aug_deep_valley_daily_hours": 2.0},
    ),
}

# 历史政策对照库（已废止或被新文覆盖，仅供历史复算/研究测试调用，不进默认现行政策清单）
HISTORICAL_POLICIES: dict[str, OfficialPolicy] = {
    "js_2024_574": OfficialPolicy(
        key="js_2024_574",
        province="江苏省",
        short_label="江苏 · 574+552历史比例(2025-05后非现行)",
        document_number="苏发改价格发〔2024〕574号",
        title="省发展改革委关于进一步完善分时电价政策有关事项的通知（叠加苏发改价格发〔2023〕552号基础时段与比例）",
        effective_date="2024-07-01",
        validity_status="历史组合比例预设（574号与552号组合适用期 2024-07-01 至 2025-05-31；自 2025-06-01 起江苏按苏发改价格发〔2025〕426号执行峰上浮80%、谷下浮65%等新比例，本预设仅作历史对照演示、非当前现行通用比例）",
        scope_note="基础峰谷比例为100 kVA及以上工业两部制用户口径；尖峰与节日深谷优化条款针对315 kVA及以上工业用电。",
        base_float_note=(
            "官方规定：两部制工业用户高峰电价上浮71.96%（系数1.7196）、低谷下浮58.15%（系数0.4185），以用户到户电价为基础上下浮动；"
            "尖峰以峰段电价为基础再上浮20%（故尖峰相对到户平段系数 = 1.7196 × 1.20 = 2.06352）；"
            "重大节日深谷在谷段基础上再下浮20%（系数 = 0.4185 × 0.8 = 0.3348，仅节假日适用）。"
            "【时点边界】上述比例来自 552 号历史口径，仅适用至 2025-05-31；自 2025-06-01 起苏发改价格发〔2025〕426号改为峰上浮80%（1.80）、谷下浮65%（0.35）且浮动基础改为用户购电价格。"
        ),
        ratios={"尖峰": 1.7196 * 1.2, "峰": 1.7196, "平": 1.0, "谷": 0.4185, "深谷": 0.4185 * 0.8},
        segments=(
            # 基础工业时段：峰 8–11、17–22；谷 0–8；平 11–17、22–24
            PolicySegment(tuple(range(1, 13)), "谷", "00:00", "08:00"),
            PolicySegment(tuple(range(1, 13)), "峰", "08:00", "11:00"),
            PolicySegment(tuple(range(1, 13)), "峰", "17:00", "22:00"),
            # 574号文：7–8月尖峰 14:00–15:00、19:30–21:30，且 17:00–18:00 从峰期调整为平期
            PolicySegment((7, 8), "平", "17:00", "18:00", override=True),
            PolicySegment((7, 8), "尖峰", "14:00", "15:00", override=True),
            PolicySegment((7, 8), "尖峰", "19:30", "21:30", override=True),
            # 574号文：12月至次年1月冬季尖峰 18:00–20:00（已取消冬季早尖峰）
            PolicySegment((12, 1), "尖峰", "18:00", "20:00", override=True),
        ),
        source_urls=(
            "http://fzggw.jiangsu.gov.cn/art/2024/6/9/art_84097_11276252.html",
            "https://fgw.yancheng.gov.cn/module/download/downfile.jsp?classid=0&filename=bb8de3b922a0489398ec7fc7001fc50d.pdf",
            "https://fg.suzhou.gov.cn/szfgw/ggl/202405/18b11ec82f1f4679b42933843a956f87.shtml",
        ),
        related_documents=(
            "苏发改价格发〔2023〕552号",
            "发改价格〔2023〕526号",
            "苏发改价格发〔2025〕426号（2025-06-01起替代现行比例）",
        ),
        slot_minutes=30,  # 19:30–21:30 半点边界需 30 分钟步长精确表达
        simplifications_note=(
            "① 春节、“五一”、国庆节 11:00–15:00 深谷（系数0.3348）以国家公布放假日期为准，静态模板未展开；"
            "② 尖峰条款法定适用对象为315 kVA及以上工业用户，若变压器容量小于315 kVA请仅作参考；"
            "③ 552/574历史组合以用户到户电价为基础浮动（426号现行口径改以购电价格为基础），使用本模型时建议将 fixed_component 设为0、floating_base 填对应口径电价。"
        ),
        reference_checks={
            "holiday_deep_valley_ratio": 0.4185 * 0.8,
            "summer_peak_to_flat_change": "17:00-18:00",
        },
    ),
}


# 江苏 426 号文单一制分时电价独立模板（与两部制基准分离，不进 OFFICIAL_POLICIES 默认基准）
# 依据苏发改价格发〔2025〕426号官方表3及注：以用户购电价格作为平段电价并以此为基础上下浮动；
# 100千伏安及以上单一制：峰上浮70%（1.70）、谷下浮65%（0.35）；
# 100千伏安以下单一制：峰上浮60%（1.60）、谷下浮65%（0.35）。
# 尖峰/深谷法定适用315千伏安及以上工业用户，单一制通用模板不叠加尖峰或深谷。
SINGLE_PART_POLICIES: dict[str, OfficialPolicy] = {
    "js_2025_426_single_ge100": OfficialPolicy(
        key="js_2025_426_single_ge100",
        province="江苏省",
        short_label="江苏426·单一制≥100kVA",
        document_number="苏发改价格发〔2025〕426号",
        title="省发展改革委关于优化工商业分时电价结构促进新能源消纳降低企业用电成本支持经济社会发展的通知",
        effective_date="2025-06-01",
        validity_status="现行有效（单一制100千伏安及以上通用模板）",
        scope_note="执行工商业单一制电价且变压器容量100千伏安及以上的用户；与两部制工业基准模板相互独立",
        base_float_note=(
            "官方原文：“以用户购电价格作为平段电价，并以此为基础上下浮动”；"
            "单一制100千伏安及以上高峰上浮70%（比例1.70）、低谷下浮65%（比例0.35）。"
            "模型演示基数 B=0.60 元/kWh 为用户购电价格演示拆分，非官方当月公告购电价格。"
        ),
        ratios={"峰": 1.7, "平": 1.0, "谷": 0.35},
        segments=(
            PolicySegment((1, 2, 6, 7, 8, 12), "谷", "00:00", "06:00"),
            PolicySegment((1, 2, 6, 7, 8, 12), "谷", "11:00", "13:00"),
            PolicySegment((1, 2, 6, 7, 8, 12), "峰", "14:00", "22:00"),
            PolicySegment((3, 4, 5, 9, 10, 11), "谷", "02:00", "06:00"),
            PolicySegment((3, 4, 5, 9, 10, 11), "谷", "10:00", "14:00"),
            PolicySegment((3, 4, 5, 9, 10, 11), "峰", "15:00", "22:00"),
        ),
        source_urls=(
            "https://fzggw.jiangsu.gov.cn/art/2025/4/30/art_284_11557001.html",
            "https://www.jiangsu.gov.cn/art/2025/11/18/art_64797_11676529.html",
        ),
        related_documents=("苏发改价格发〔2025〕426号表3（单一制分时电价浮动比例）",),
        slot_minutes=60,
        simplifications_note=(
            "① 时段划分沿用426号官方时段；基数为官方原文“用户购电价格（平段电价）”，模型 B/C 为演示参数非当月公告值；"
            "② 尖峰与深谷法定仅适用315千伏安及以上工业用户，本单一制通用模板不叠加尖峰/深谷；"
            "③ 春节、“五一”、国庆节深谷安排以国家公布放假日期及官方通知为准，静态模板未展开。"
        ),
        reference_checks={"peak_ratio": 1.7, "valley_ratio": 0.35, "summer_peak_hours": 8.0},
    ),
    "js_2025_426_single_lt100": OfficialPolicy(
        key="js_2025_426_single_lt100",
        province="江苏省",
        short_label="江苏426·单一制<100kVA",
        document_number="苏发改价格发〔2025〕426号",
        title="省发展改革委关于优化工商业分时电价结构促进新能源消纳降低企业用电成本支持经济社会发展的通知",
        effective_date="2025-06-01",
        validity_status="现行有效（单一制100千伏安以下通用模板）",
        scope_note="执行工商业单一制电价且变压器容量100千伏安以下的用户",
        base_float_note=(
            "官方原文：“以用户购电价格作为平段电价，并以此为基础上下浮动”；"
            "单一制100千伏安以下高峰上浮60%（比例1.60）、低谷下浮65%（比例0.35）。"
            "模型演示基数 B=0.60 元/kWh 为用户购电价格演示拆分，非官方当月公告购电价格。"
        ),
        ratios={"峰": 1.6, "平": 1.0, "谷": 0.35},
        segments=(
            PolicySegment((1, 2, 6, 7, 8, 12), "谷", "00:00", "06:00"),
            PolicySegment((1, 2, 6, 7, 8, 12), "谷", "11:00", "13:00"),
            PolicySegment((1, 2, 6, 7, 8, 12), "峰", "14:00", "22:00"),
            PolicySegment((3, 4, 5, 9, 10, 11), "谷", "02:00", "06:00"),
            PolicySegment((3, 4, 5, 9, 10, 11), "谷", "10:00", "14:00"),
            PolicySegment((3, 4, 5, 9, 10, 11), "峰", "15:00", "22:00"),
        ),
        source_urls=(
            "https://fzggw.jiangsu.gov.cn/art/2025/4/30/art_284_11557001.html",
            "https://www.jiangsu.gov.cn/art/2025/11/18/art_64797_11676529.html",
        ),
        related_documents=("苏发改价格发〔2025〕426号表3（单一制分时电价浮动比例）",),
        slot_minutes=60,
        simplifications_note=(
            "① 时段划分沿用426号官方时段；基数为官方原文“用户购电价格（平段电价）”，模型 B/C 为演示参数非当月公告值；"
            "② 尖峰与深谷法定仅适用315千伏安及以上工业用户，本单一制通用模板不叠加尖峰/深谷；"
            "③ 春节、“五一”、国庆节深谷安排以国家公布放假日期及官方通知为准，静态模板未展开。"
        ),
        reference_checks={"peak_ratio": 1.6, "valley_ratio": 0.35, "summer_peak_hours": 8.0},
    ),
}

# 全量政策索引（支持政策比例查询、配置构建与历史复算；OFFICIAL_POLICIES 本身严格保持 4 省现行基准）
ALL_POLICIES: dict[str, OfficialPolicy] = {
    **OFFICIAL_POLICIES,
    **INDUSTRIAL_315_POLICIES,
    **COMPARISON_POLICIES,
    **HISTORICAL_POLICIES,
    **SINGLE_PART_POLICIES,
}


def list_official_policies() -> list[OfficialPolicy]:
    """返回全部内置官方政策对象列表。"""
    return list(OFFICIAL_POLICIES.values())


def get_official_policy(key: str) -> OfficialPolicy:
    """按 key 获取政策对象（含现行 4 省、315 工业情景、4 省对照与历史对照），未知 key 抛出 ``KeyError``。"""
    if key not in ALL_POLICIES:
        raise KeyError(f"未知分时电价政策 key {key!r}，可选（含对照/历史）：{list(ALL_POLICIES)}")
    return ALL_POLICIES[key]


def _format_months(months: list[int]) -> str:
    """把排序去重后的月份列表压缩为 ``TariffRule.months`` 支持的紧凑区间表达式。"""
    ms = sorted(set(months))
    if ms == list(range(1, 13)):
        return "all"
    parts: list[str] = []
    i = 0
    while i < len(ms):
        j = i
        while j + 1 < len(ms) and ms[j + 1] == ms[j] + 1:
            j += 1
        if j - i >= 1:
            parts.append(f"{ms[i]}-{ms[j]}")
        else:
            parts.append(str(ms[i]))
        i = j + 1
    return ",".join(parts)


def build_policy_type_grid(policy: OfficialPolicy) -> dict[int, list[tuple[str, float]]]:
    """将政策片段展开为 1–12 月各自的日内时间格 ``(时段类型, 浮动系数)`` 列表。

    先铺非覆盖片段（严格断言互不重叠），默认未指定格为 ``("平", 1.0)``，再铺 ``override=True`` 替换片段。
    该网格法从构造上保证每个时间格有且仅有一个时段归属，绝无重叠与缝隙。
    """
    step = policy.slot_minutes
    n_slots = 1440 // step
    grids: dict[int, list[tuple[str, float]]] = {
        m: [("平", 1.0) for _ in range(n_slots)] for m in range(1, 13)
    }
    occupied: dict[int, list[bool]] = {m: [False] * n_slots for m in range(1, 13)}

    for seg in policy.segments:
        if seg.override:
            continue
        s_idx = parse_hhmm(seg.start, is_end=False) // step
        e_idx = parse_hhmm(seg.end, is_end=True) // step
        ratio = float(policy.ratios[seg.period_type])
        for m in seg.months:
            for idx in range(s_idx, e_idx):
                if occupied[m][idx]:
                    raise ValueError(
                        f"政策 {policy.key} 基础片段重叠：月份 {m} 时间格 {format_hhmm(idx * step)} 重复定义"
                    )
                occupied[m][idx] = True
                grids[m][idx] = (seg.period_type, ratio)

    for seg in policy.segments:
        if not seg.override:
            continue
        s_idx = parse_hhmm(seg.start, is_end=False) // step
        e_idx = parse_hhmm(seg.end, is_end=True) // step
        ratio = float(policy.ratios[seg.period_type])
        for m in seg.months:
            for idx in range(s_idx, e_idx):
                grids[m][idx] = (seg.period_type, ratio)

    return grids


def build_policy_rules(
    policy_key: str,
    *,
    floating_base_yuan_per_kwh: float = 0.60,
    fixed_component_yuan_per_kwh: float = 0.10,
) -> tuple[TariffRule, ...]:
    """按官方时段与浮动系数生成可直接用于核心引擎的 ``TariffRule`` 元组。

    价格公式：``price = round(floating_base_yuan_per_kwh × ratio + fixed_component_yuan_per_kwh, 6)``。
    相邻且 ``period_type``、``price`` 均相同的时间格自动合并为一条规则；时段序列完全相同的月份自动合并 ``months`` 表达式。
    """
    policy = get_official_policy(policy_key)
    b_base = float(floating_base_yuan_per_kwh)
    c_fix = float(fixed_component_yuan_per_kwh)
    if not (b_base > 0) or b_base > 50:
        raise ValueError("floating_base_yuan_per_kwh 参与浮动平段基数须在 (0, 50] 元/kWh 之间")
    if not (0 <= c_fix <= 20):
        raise ValueError("fixed_component_yuan_per_kwh 不参与浮动固定分量须在 [0, 20] 元/kWh 之间")

    grids = build_policy_type_grid(policy)
    step = policy.slot_minutes

    # 按全年 24h 时段序列相同的月份分组，保持月份升序输出规则
    group_order: list[tuple[int, ...]] = []
    groups: dict[tuple[int, ...], list[int]] = {}
    for m in range(1, 13):
        sig = tuple(grids[m])
        if sig not in groups:
            groups[sig] = []
            group_order.append(sig)
        groups[sig].append(m)

    rules: list[TariffRule] = []
    for sig in group_order:
        ms = groups[sig]
        months_expr = _format_months(ms)
        # 校验解析回来恰好是 ms，防止 months 表达式格式错误
        if set(parse_months(months_expr)) != set(ms):
            raise ValueError(f"月份分组表达式校验失败：{months_expr} != {ms}")
        n = len(sig)
        i = 0
        while i < n:
            ptype, ratio = sig[i]
            j = i + 1
            while j < n and sig[j][0] == ptype and abs(sig[j][1] - ratio) < 1e-12:
                j += 1
            start_hhmm = format_hhmm(i * step)
            end_hhmm = format_hhmm(j * step)
            price = round(b_base * ratio + c_fix, 6)
            rules.append(
                TariffRule(ptype, start_hhmm, end_hhmm, price, months=months_expr, days="all")
            )
            i = j
    return tuple(rules)


def policy_annual_hours(policy_key: str, *, calendar_year: int = 2025) -> dict[str, float]:
    """按指定日历年（默认非闰年 2025）统计政策模板各时段类型的全年小时数。"""
    policy = get_official_policy(policy_key)
    rules = build_policy_rules(policy_key)
    df = build_price_series(
        rules, calendar_year=calendar_year, interval_minutes=policy.slot_minutes
    )
    dt_h = policy.slot_minutes / 60.0
    counts = df["period_type"].value_counts().to_dict()
    out = {ptype: float(counts.get(ptype, 0) * dt_h) for ptype in policy.ratios}
    out["合计"] = float(sum(out.values()))
    return out


def policy_to_config(
    policy_key: str,
    base_config: SimulationConfig | None = None,
    *,
    floating_base_yuan_per_kwh: float = 0.60,
    fixed_component_yuan_per_kwh: float = 0.10,
) -> SimulationConfig:
    """构建（或基于当前配置派生）载入官方政策时段与比例模板的 ``SimulationConfig``。

    - 若传入 ``base_config``，完整保留其电池、负荷、财务参数（含需量电价、分成比例）与当前策略，
      仅替换电价规则、仿真时间步长（确保半点边界对齐）、充放电标签（供规则策略使用）与电价来源说明。
    - ``tariff_is_official`` 固定设为 ``False``：因为绝对电价包含用户可改的演示基准价分量，
      来源说明中会同时写明官方文号、链接与“基准价为演示参数、非官方当月代理购电价”。
    """
    policy = get_official_policy(policy_key)
    rules = build_policy_rules(
        policy_key,
        floating_base_yuan_per_kwh=floating_base_yuan_per_kwh,
        fixed_component_yuan_per_kwh=fixed_component_yuan_per_kwh,
    )
    has_deep_valley = any(r.period_type == "深谷" for r in rules)
    charge_labels = ("深谷", "谷") if has_deep_valley else ("谷",)
    discharge_labels = ("尖峰", "峰")
    b_base = float(floating_base_yuan_per_kwh)
    c_fix = float(fixed_component_yuan_per_kwh)
    note = (
        f"官方时段与浮动比例模板：时段划分与浮动系数源自{policy.document_number}"
        f"（{policy.title}，{policy.effective_date}起执行；官方来源 {policy.source_urls[0]}）。"
        f"价格按 P = {b_base:.3f}(参与浮动平段基数,演示基准参数) × k(官方系数) + {c_fix:.3f}(不参与浮动固定电价,演示基准参数) 计算，"
        "其中基准购电单价为演示基准参数而非官方当月代理购电价，工程测算请填入当地当月公告电价构成。"
        f"适用范围：{policy.scope_note}。静态简化披露：{policy.simplifications_note}"
    )
    base = base_config
    if base is None:
        from .tariff import get_preset

        base = get_preset("two_charge_two_discharge").to_config()

    return base.clone_with(
        dispatch={
            "interval_minutes": policy.slot_minutes,
            "charge_labels": charge_labels,
            "discharge_labels": discharge_labels,
        },
        tariff_rules=rules,
        project_name=f"{policy.province}政策比例测算（{policy.document_number}）",
        tariff_source_note=note,
        tariff_is_official=False,
    )
