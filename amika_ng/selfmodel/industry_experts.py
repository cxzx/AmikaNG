"""自研全球行业专家工具箱（纯 NumPy/ndarray）。

提供“全球行业专家团”路由与分析任务书：
- 覆盖 30+ 主要行业，含中英俄关键词、价值链、核心指标、常用框架、风险与合规关注点；
- ``rank_industries`` 用 ndarray 词汇重合 + 地区加权把问题路由到最匹配的行业专家；
- ``expert_brief`` 输出主专家、区域差异、分析框架、关键问题、KPI、证据清单与提示词；
- ``expert_panel`` 对复合问题组建跨行业专家小组并分工；
- 只给分析框架与核查清单，不编造实时市场数字、法规条文或引用。
"""
from __future__ import annotations

import re
from typing import Any, Optional

import numpy as np

VERSION = "0.41.0-selfmodel-core"

# 地区标签：GLOBAL / NA / EU / CN / JP / KR / IN / SEA / RU / CIS / MEA / LATAM / AF / AU
REGION_ALIASES: dict[str, tuple[str, ...]] = {
    "NA": ("united states", "usa", "us", "canada", "北美", "美国", "加拿大", "сша", "канада"),
    "EU": ("europe", "eu", "germany", "france", "uk", "britain", "italy", "spain", "netherlands",
           "欧洲", "欧盟", "德国", "法国", "英国", "意大利", "西班牙", "荷兰", "европа", "германия"),
    "CN": ("china", "mainland", "中国", "国内", "大陆", "китай"),
    "JP": ("japan", "日本", "япония"),
    "KR": ("korea", "south korea", "韩国", "корея"),
    "IN": ("india", "印度", "индия"),
    "SEA": ("southeast asia", "asean", "vietnam", "indonesia", "thailand", "malaysia", "singapore",
            "东南亚", "越南", "印尼", "泰国", "马来西亚", "新加坡"),
    "RU": ("russia", "russian", "俄罗斯", "俄国", "россия", "рф"),
    "CIS": ("cis", "kazakhstan", "uzbekistan", "kyrgyzstan", "belarus", "armenia", "独联体", "中亚", "哈萨克斯坦", "乌兹别克斯坦", "吉尔吉斯斯坦", "白俄罗斯", "снг", "казахстан", "узбекистан", "кыргызстан", "беларусь", "армения"),
    "MEA": ("middle east", "gulf", "saudi", "uae", "africa", "中东", "海湾", "沙特", "阿联酋", "非洲",
            "ближний восток", "африка"),
    "LATAM": ("latin america", "brazil", "mexico", "chile", "拉美", "巴西", "墨西哥", "智利", "латинская америка"),
    "AU": ("australia", "new zealand", "澳洲", "澳大利亚", "新西兰", "австралия"),
}

REGION_NOTES: dict[str, dict[str, Any]] = {
    "GLOBAL": {"name": "全球", "focus": ["按区域拆需求、渠道、支付与合规", "汇率与地缘风险", "跨市场产品本地化"]},
    "NA": {"name": "北美", "focus": ["成熟订阅/合同采购", "各州与联邦监管差异", "高人力成本推动自动化"]},
    "EU": {"name": "欧洲", "focus": ["数据保护与隐私合规", "可持续/碳披露要求", "多语言与本地实体"]},
    "CN": {"name": "中国", "focus": ["完整供应链与规模效应", "平台生态与渠道碎片化", "行业监管与资质"]},
    "JP": {"name": "日本", "focus": ["重长期关系与质量稳定", "渠道层级多", "本地化与售后要求高"]},
    "KR": {"name": "韩国", "focus": ["大集团生态集中", "线上渠道强", "认证与本地合作方"]},
    "IN": {"name": "印度", "focus": ["价格敏感与规模分层", "各邦法规差异", "本地支付与语言多样"]},
    "SEA": {"name": "东南亚", "focus": ["多国多语言", "移动优先与支付碎片化", "渠道依赖本地伙伴"]},
    "RU": {"name": "俄罗斯", "focus": ["进口替代与本地供应链", "支付/结算与物流通道变化", "技术标准与认证要求", "本地语言与经销网络"]},
    "CIS": {"name": "独联体/中亚", "focus": ["区域经销与物流枢纽", "价格梯队差异", "本地语言与合规文件"]},
    "MEA": {"name": "中东与非洲", "focus": ["海湾国家项目制采购", "本地代理与主权基金", "非洲多国差异大需单列"]},
    "LATAM": {"name": "拉丁美洲", "focus": ["本地制造与关税", "高通胀与外汇波动", "西语/葡语运营"]},
    "AU": {"name": "澳洲", "focus": ["高人工成本", "严格标准与本地认证", "亚太时区协同"]},
}

# 每个专家：中文名 / 英文名 / 大类 / 关键词 / 价值链 / KPI / 框架 / 风险 / 合规点 / 分析步骤
_EXPERTS_RAW: list[dict[str, Any]] = [
    {"id": "software_cloud", "zh": "企业软件与云计算", "en": "Enterprise Software & Cloud", "cat": "科技与通信",
     "kw": ["saas", "cloud", "enterprise software", "subscription", "arr", "mrr", "cac", "ltv", "churn", "platform",
            "软件", "云计算", "订阅", "企业服务", "留存", "获客成本", "生命周期价值", "流失率", "数字化转型",
            "облачные", "saas", "подписка"],
     "chain": ["基础设施/IaaS", "平台/PaaS", "应用/SaaS", "渠道与集成商", "客户成功"],
     "kpis": ["ARR/MRR", "Net Revenue Retention", "CAC Payback", "Gross Margin", "Logo & Dollar Churn", "Rule of 40"],
     "frameworks": ["TAM/SAM/SOM", "Land-and-Expand", "Unit Economics", "Cohort Retention", "PMF 验证"],
     "risks": ["续费与净留存下滑", "大客户定制拖累毛利", "云资源成本失控", "同质化价格战", "数据迁移与锁定争议"],
     "rules": ["数据跨境与隐私", "SLA 与数据处理协议", "开源与知识产权审计"]},
    {"id": "ai_data", "zh": "人工智能与数据服务", "en": "AI & Data Services", "cat": "科技与通信",
     "kw": ["ai", "ml", "llm", "model", "inference", "training", "data platform", "analytics", "annotation", "gpu",
            "人工智能", "大模型", "推理", "训练", "数据标注", "算力", "算法", "数据治理",
            "искусственный интеллект", "данные", "модель"],
     "chain": ["数据采集/标注", "算力与框架", "基础模型", "应用集成", "持续评测与安全"],
     "kpis": ["推理单位成本", "首 token 延迟", "任务准确率/胜率", "数据覆盖率", "GPU 利用率", "安全拦截率"],
     "frameworks": ["Evaluation-first", "Cost/Latency/Quality 三角", "Human-in-the-loop", "数据飞轮", "风险分级"],
     "risks": ["评测与真实场景脱节", "训练数据版权与隐私", "幻觉与提示注入", "算力成本不可预测", "模型切换锁定"],
     "rules": ["训练数据来源可追溯", "个人信息保护", "生成内容标识", "高风险场景人工复核"]},
    {"id": "semiconductor", "zh": "半导体与电子元器件", "en": "Semiconductors & Electronics", "cat": "科技与通信",
     "kw": ["chip", "semiconductor", "wafer", "foundry", "eda", "memory", "packaging", "pcb", "sensor",
            "芯片", "半导体", "晶圆", "代工", "封装", "存储器", "元器件", "传感器", "供应链",
            "полупроводник", "чип", "плата"],
     "chain": ["材料/设备", "设计/EDA", "晶圆制造", "封装测试", "模组/终端", "分销"],
     "kpis": ["良率", "产能利用率", "晶圆均价", "库存周转", "交期", "研发占收入比", "集中度"],
     "frameworks": ["产能-库存-需求周期", "制程/制式路线图", "Design Win 漏斗", "BOM 成本拆解", "供应链双源"],
     "risks": ["单点供应与出口管制", "高固定成本周期波动", "库存贬值", "技术路线切换", "设备与材料卡点"],
     "rules": ["出口管制与实体清单", "环保与危化品", "知识产权与专利交叉许可"]},
    {"id": "telecom", "zh": "电信与网络运营", "en": "Telecom & Network Operators", "cat": "科技与通信",
     "kw": ["telecom", "carrier", "5g", "fiber", "broadband", "spectrum", "network", "arpu", "subscriber",
            "电信", "运营商", "光纤", "宽带", "频谱", "用户数", "基站", "网络",
            "телеком", "связь", "оператор", "сеть"],
     "chain": ["频谱/牌照", "网络建设", "运营与计费", "渠道/生态", "政企与消费者服务"],
     "kpis": ["ARPU", "离网率", "每用户数据流量", "网络资本开支占收入", "EBITDA 率", "用户份额"],
     "frameworks": ["ARPU×用户数", "网络投资回报", "频谱与覆盖规划", "捆绑套餐留存"],
     "risks": ["牌照与频谱成本", "价格竞争", "网络设备供应风险", "重资产回报周期", "安全与中断事故"],
     "rules": ["通信牌照与频谱许可", "互联互通与普遍服务", "数据留存与通信安全"]},
    {"id": "cybersecurity", "zh": "网络安全与合规科技", "en": "Cybersecurity & RegTech", "cat": "科技与通信",
     "kw": ["security", "cyber", "zero trust", "soc", "identity", "encryption", "compliance", "privacy", "risks",
            "网络安全", "零信任", "身份认证", "加密", "合规", "隐私", "风控",
            "кибербезопасность", "безопасность", "комплаенс"],
     "chain": ["资产与身份", "边界/终端", "检测响应", "数据安全", "合规审计与保险"],
     "kpis": ["MTTR", "告警误报率", "覆盖率", "漏洞修复周期", "身份权限合规率", "单账号成本"],
     "frameworks": ["零信任", "NIST 类控制域", "纵深防御", "威胁建模", "最小权限"],
     "risks": ["供应链攻击", "告警疲劳", "策略过严影响体验", "合规证据缺失", "勒索与业务中断"],
     "rules": ["事件通报时限", "数据保护与加密要求", "等保/行业监管审计", "外包与云安全责任"]},
    {"id": "automotive", "zh": "汽车与智能出行", "en": "Automotive & Mobility", "cat": "制造与能源",
     "kw": ["automotive", "ev", "vehicle", "oem", "supplier", "battery", "adas", "charging", "dealership",
            "汽车", "新能源车", "整车", "电池", "充电", "经销", "智能驾驶", "零部件",
            "автомобиль", "электромобиль", "батарея", "производство"],
     "chain": ["原材料", "三电/零部件", "整车制造", "经销/直营", "充电/售后/金融"],
     "kpis": ["单车毛利", "产能利用率", "库存天数", "交付量", "电池成本/千瓦时", "售后保有量"],
     "frameworks": ["平台化与路线图", "单车经济模型", "渠道库存与订单", "产能爬坡曲线", "售后全生命周期"],
     "risks": ["价格战与库存积压", "电池与芯片供应", "安全召回", "渠道利益冲突", "补贴与关税变化"],
     "rules": ["车辆安全与排放/续航认证", "召回制度", "数据与智能驾驶责任", "电池回收"]},
    {"id": "aerospace", "zh": "航空航天与防务", "en": "Aerospace & Defense", "cat": "制造与能源",
     "kw": ["aerospace", "aviation", "aircraft", "defense", "space", "satellite", "mro", "drones",
            "航空", "航天", "飞机", "防务", "卫星", "无人机", "维修",
            "аэрокосмическая", "авиация", "спутник", "оборонка"],
     "chain": ["研发设计", "机体/发动机", "航电与系统", "总装", "MRO/运营"],
     "kpis": ["订单储备", "交付节拍", "研发周期", "单机成本", "适航可靠性", "MRO 毛利率"],
     "frameworks": ["订单储备转化", "生命周期成本", "适航取证路径", "供应链长周期管理"],
     "risks": ["长研发周期", "认证延期", "供应链单点", "出口管制", "安全事件"],
     "rules": ["适航认证", "出口管制与最终用户审查", "质量体系与安全监督"]},
    {"id": "industrial_equipment", "zh": "工业制造与自动化", "en": "Industrial Manufacturing & Automation", "cat": "制造与能源",
     "kw": ["manufacturing", "factory", "automation", "plc", "robot", "lean", "oee", "cnc", "supply", "maintenance",
            "制造", "工厂", "自动化", "机器人", "精益", "设备", "产线", "数控", "维护",
            "производство", "завод", "автоматизация", "станок"],
     "chain": ["原材料", "零部件", "整机/设备", "系统集成", "运维与备件"],
     "kpis": ["OEE", "单位制造成本", "一次合格率", "库存周转", "设备停机时长", "人均产值"],
     "frameworks": ["精益/六西格玛", "OEE = 可用率×性能×质量", "产能规划", "总拥有成本", "make-or-buy"],
     "risks": ["需求周期", "关键件断供", "设备老化", "质量批量事故", "技工短缺"],
     "rules": ["机械/电气安全", "环保排放", "职业健康", "质量体系认证"]},
    {"id": "robotics", "zh": "机器人与具身智能", "en": "Robotics & Embodied AI", "cat": "制造与能源",
     "kw": ["robotics", "robot", "humanoid", "servo", "actuator", "manipulation", "navigation", "amr", "agv",
            "机器人", "机械臂", "具身智能", "伺服", "减速器", "导航", "抓取",
            "робот", "манипулятор", "автоматизация"],
     "chain": ["核心零部件", "本体", "控制/算法", "系统集成", "场景运维"],
     "kpis": ["单台成本", "MTBF", "节拍", "抓取成功率", "人工替代比", "回本周期"],
     "frameworks": ["场景-任务拆解", "回本周期模型", "仿真到部署", "安全人机协作"],
     "risks": ["长尾场景失败", "硬件成本高", "部署交付重", "安全认证", "维护网络不足"],
     "rules": ["机械安全与人机协作标准", "数据采集隐私", "出口与关键件管制"]},
    {"id": "oil_gas", "zh": "石油天然气", "en": "Oil & Gas", "cat": "制造与能源",
     "kw": ["oil", "gas", "upstream", "midstream", "downstream", "refining", "lng", "pipeline", "drilling",
            "石油", "天然气", "上游", "炼化", "管道", "钻井", "液化气",
            "нефть", "газ", "нефтегаз", "переработка"],
     "chain": ["勘探", "开发/生产", "集输储运", "炼化", "贸易与零售"],
     "kpis": ["桶油成本", "储量替代率", "炼厂开工率", "裂解价差", "单位碳排放", "产量"],
     "frameworks": ["储量-产量-价格", "项目经济性 NPV/IRR", "炼油化工价差", "商品价格情景分析"],
     "risks": ["价格周期", "地缘与制裁", "资产生命周期", "安全环保事故", "资本开支超支"],
     "rules": ["勘探开发许可", "碳排与甲烷控制", "安全重大危险源", "贸易结算与制裁合规"]},
    {"id": "renewables", "zh": "新能源与电力转型", "en": "Renewables & Energy Transition", "cat": "制造与能源",
     "kw": ["renewable", "solar", "wind", "hydrogen", "storage", "grid", "carbon", "lcoe", "ppa", "battery",
            "新能源", "光伏", "风电", "储能", "氢能", "电网", "碳资产", "度电成本",
            "возобновляемая", "солнечная", "ветер", "накопитель"],
     "chain": ["设备制造", "电站开发", "EPC 建设", "并网运营", "交易与运维"],
     "kpis": ["LCOE", "等效利用小时", "弃光弃风率", "PPA 价格", "融资成本", "碳减排量"],
     "frameworks": ["LCOE 拆解", "项目融资模型", "电网消纳与储能配比", "全生命周期碳核算"],
     "risks": ["补贴与电价政策", "并网消纳", "设备衰减", "融资与汇率", "供应链产能过剩"],
     "rules": ["并网与电力市场规则", "绿证/碳市场", "用地与环评", "设备安全认证"]},
    {"id": "chemicals", "zh": "化工与新材料", "en": "Chemicals & Advanced Materials", "cat": "制造与能源",
     "kw": ["chemical", "material", "polymer", "coating", "catalyst", "specialty", "commodity", "plant",
            "化工", "新材料", "聚合物", "涂料", "催化剂", "特种化学品", "装置",
            "химия", "материалы", "полимер"],
     "chain": ["基础原料", "中间体", "聚合物/特种材料", "配方应用", "分销"],
     "kpis": ["开工率", "价差/毛利", "单位能耗", "牌号切换次数", "安全工时", "库存天数"],
     "frameworks": ["价差分析", "一体化成本曲线", "产品组合管理", "装置检修计划"],
     "risks": ["原料价格波动", "安全环保事故", "产能过剩", "客户认证周期", "危化品物流"],
     "rules": ["危化品登记与运输", "排放与危废", "REACH 类注册", "园区安全"]},
    {"id": "mining_metals", "zh": "矿业与金属", "en": "Mining & Metals", "cat": "制造与能源",
     "kw": ["mining", "metal", "copper", "lithium", "steel", "aluminum", "ore", "smelting", "mineral", "royalty",
            "矿业", "金属", "铜", "锂", "钢铁", "铝", "矿石", "冶炼", "矿产",
            "горнодобыча", "металл", "руда", "литий"],
     "chain": ["勘探", "矿山开采", "选矿", "冶炼加工", "贸易与回收"],
     "kpis": ["单位现金成本", "品位", "回收率", "储量寿命", "资本强度", "吨碳排"],
     "frameworks": ["现金成本曲线", "矿山寿命计划", "长期价格假设", "资源国风险矩阵"],
     "risks": ["商品价格与汇率", "资源国政策", "社区与环保", "安全与尾矿", "品位下降"],
     "rules": ["采矿权与出让", "尾矿与生态修复", "原住民/社区协商", "冲突矿产与制裁"]},
    {"id": "construction_realestate", "zh": "建筑与房地产", "en": "Construction & Real Estate", "cat": "基础设施与运输",
     "kw": ["construction", "real estate", "property", "building", "contractor", "infrastructure", "lease", "occupancy",
            "建筑", "房地产", "物业", "施工", "承包", "租赁", "入住率", "基建",
            "строительство", "недвижимость", "объект"],
     "chain": ["土地/规划", "设计", "施工总包", "供应链", "销售/运营/物业"],
     "kpis": ["去化周期", "毛利率", "回款周期", "出租率", "NOI/资本化率", "安全事故率"],
     "frameworks": ["项目 IRR/现金流", "土地-售价-建安成本", "运营 NOI", "进度-成本-质量三角"],
     "risks": ["利率与融资", "预售与现金流", "工期延误", "材料人工涨价", "规划与审批"],
     "rules": ["规划许可与施工资质", "预售资金监管", "工程质量与安全", "物业与租赁法规"]},
    {"id": "logistics", "zh": "物流与供应链", "en": "Logistics & Supply Chain", "cat": "基础设施与运输",
     "kw": ["logistics", "supply chain", "freight", "warehouse", "inventory", "last mile", "shipping", "customs", "3pl",
            "物流", "供应链", "仓储", "库存", "干线", "配送", "清关", "货代",
            "логистика", "склад", "доставка", "цепочка поставок"],
     "chain": ["采购/货代", "干线运输", "仓储分拣", "末端配送", "逆向物流"],
     "kpis": ["履约时效", "单票成本", "库存周转", "仓容利用率", "妥投率", "破损率"],
     "frameworks": ["网络规划", "库存-服务平衡", "总到岸成本", "承运商组合"],
     "risks": ["运价波动", "口岸拥堵", "库存错配", "旺季爆仓", "货损与丢件"],
     "rules": ["海关与原产地", "危险品运输", "承运合同与责任", "数据与隐私"]},
    {"id": "utilities", "zh": "公用事业与水处理", "en": "Utilities & Water", "cat": "基础设施与运输",
     "kw": ["utility", "electricity", "water", "waste", "wastewater", "tariff", "grid", "regulated", "municipal",
            "公用事业", "电力", "水务", "固废", "污水", "电价", "特许经营", "市政",
            "коммунальные", "вода", "электроэнергия", "тариф"],
     "chain": ["资源取用", "输配网络", "计量收费", "客户服务", "资产维护"],
     "kpis": ["线损率/漏损率", "单位运营成本", "收缴率", "资产可靠性", "资本开支占比", "客户满意度"],
     "frameworks": ["监管资产回报", "水/电平衡表", "资产全生命周期", "峰谷负荷管理"],
     "risks": ["价格管制", "管网老化", "气候与灾害", "欠费", "投资回报滞后"],
     "rules": ["特许经营与价格听证", "水质/排放标准", "安全供应义务", "环保信息披露"]},
    {"id": "healthcare", "zh": "医疗健康与医院运营", "en": "Healthcare & Providers", "cat": "生命科学与消费",
     "kw": ["healthcare", "hospital", "clinic", "patient", "reimbursement", "diagnosis", "telehealth", "care", "drg",
            "医疗", "医院", "诊所", "患者", "医保", "诊疗", "康复", "远程医疗",
            "здравоохранение", "больница", "пациент", "клиника"],
     "chain": ["预防/筛查", "诊断", "治疗", "支付方", "康复与随访"],
     "kpis": ["单床产出", "平均住院日", "药耗占比", "患者流量", "复诊率", "医保拒付率"],
     "frameworks": ["临床路径", "支付方式与病种成本", "容量与排班", "患者旅程"],
     "risks": ["医疗安全", "支付控费", "人才流失", "设备利用率低", "隐私泄露"],
     "rules": ["执业许可", "病历与隐私保护", "医保合规与反欺诈", "药械追溯"]},
    {"id": "pharma_biotech", "zh": "制药与生物科技", "en": "Pharma & Biotech", "cat": "生命科学与消费",
     "kw": ["pharma", "drug", "clinical", "trial", "fda", "pipeline", "patent", "biotech", "vaccine", "gmp",
            "制药", "药物", "临床试验", "研发管线", "专利", "生物科技", "疫苗", "生产质量",
            "фарма", "лекарство", "клинические", "патент"],
     "chain": ["靶点发现", "临床前", "临床试验", "注册生产", "准入与商业化"],
     "kpis": ["管线成功率", "临床入组速度", "研发费用率", "单患者成本", "上市后放量", "专利剩余年限"],
     "frameworks": ["管线风险调整 NPV", "试验设计分期决策", "专利悬崖", "市场准入路径"],
     "risks": ["临床失败", "审批延迟", "专利到期", "定价与集采", "生产质量事故"],
     "rules": ["GLP/GCP/GMP", "药品注册与审批", "伦理审查", "价格与医保谈判"]},
    {"id": "medical_devices", "zh": "医疗器械与诊断", "en": "Medical Devices & Diagnostics", "cat": "生命科学与消费",
     "kw": ["medical device", "diagnostic", "ivd", "imaging", "implant", "regulatory", "510k", "ce mark",
            "医疗器械", "诊断", "体外诊断", "影像", "植入", "注册证", "耗材",
            "медизделия", "диагностика", "оборудование"],
     "chain": ["研发", "注册临床", "生产", "经销/入院", "售后与耗材"],
     "kpis": ["单台产出", "试剂封顶率", "装机量", "注册周期", "召回率", "毛利率"],
     "frameworks": ["装机-耗材模型", "注册路径图", "医院采购流程", "质量体系审核"],
     "risks": ["注册周期长", "集采降价", "临床事故", "渠道库存", "关键部件供应"],
     "rules": ["医疗器械注册/备案", "质量体系与不良事件", "广告与临床宣称", "数据隐私"]},
    {"id": "agrifood", "zh": "农业与食品加工", "en": "Agriculture & Food Processing", "cat": "生命科学与消费",
     "kw": ["agriculture", "farm", "crop", "food", "livestock", "cold chain", "fertilizer", "seed", "yield",
            "农业", "农场", "作物", "食品", "畜牧", "冷链", "肥料", "种子", "亩产",
            "сельское хозяйство", "еда", "урожай", "ферма"],
     "chain": ["农资", "种植/养殖", "加工", "冷链物流", "品牌/渠道"],
     "kpis": ["亩均收益", "单产", "损耗率", "饲料/农资成本", "冷链完好率", "食品安全抽检合格率"],
     "frameworks": ["农时与现金流", "产出-价格-成本", "订单农业", "损耗链分析"],
     "risks": ["天气与病害", "价格周期", "农残/食安", "农资账期", "冷链断链"],
     "rules": ["农药化肥使用规范", "食品标签与追溯", "动物防疫", "进口检疫"]},
    {"id": "consumer_retail", "zh": "消费品与零售电商", "en": "Consumer & Retail/E-commerce", "cat": "生命科学与消费",
     "kw": ["retail", "ecommerce", "consumer", "brand", "sku", "store", "gmv", "conversion", "inventory", "cpg",
            "零售", "电商", "消费", "品牌", "门店", "转化率", "客单价", "复购", "库存",
            "ритейл", "потребитель", "магазин", "электронная коммерция"],
     "chain": ["产品/品牌", "生产代工", "经销/平台", "门店/仓配", "会员与复购"],
     "kpis": ["同店增长", "GMV", "转化率", "客单价", "复购率", "动销率", "退货率"],
     "frameworks": ["人货场", "单店模型", "SKU 贡献度", "价格-促销弹性", "全渠道库存"],
     "risks": ["库存过季", "流量成本上升", "价格体系乱", "渠道冲突", "食安/质量投诉"],
     "rules": ["广告与促销合规", "产品标签与质量", "消费者权益/退货", "电商平台规则"]},
    {"id": "hospitality", "zh": "酒店旅游与体验", "en": "Hospitality & Tourism", "cat": "生命科学与消费",
     "kw": ["hotel", "tourism", "travel", "restaurant", "booking", "revpar", "occupancy", "experience", "airline",
            "酒店", "旅游", "餐饮", "民宿", "入住率", "客房价", "景区", "文旅",
            "туризм", "отель", "ресторан", "путешествие"],
     "chain": ["资源/景区", "预订/分销", "住宿餐饮", "体验/活动", "会员与复购"],
     "kpis": ["RevPAR", "入住率", "ADR", "餐饮毛利率", "客评分", "获客成本"],
     "frameworks": ["RevPAR = ADR×入住率", "季节性与收益管理", "单店模型", "渠道佣金比较"],
     "risks": ["季节波动", "差评与口碑", "人工成本", "平台佣金", "安全与卫生"],
     "rules": ["消防与卫生许可", "价格与退改规则", "外籍接待登记", "数据与隐私"]},
    {"id": "banking", "zh": "银行与信贷", "en": "Banking & Credit", "cat": "金融与专业服务",
     "kw": ["bank", "credit", "loan", "deposit", "npl", "nim", "capital", "liquidity", "branch", "mortgage",
            "银行", "信贷", "贷款", "存款", "净息差", "不良率", "资本充足率", "风控",
            "банк", "кредит", "депозит", "ставка"],
     "chain": ["负债/存款", "授信", "风控与定价", "贷后管理", "资本与流动性"],
     "kpis": ["NIM", "不良率", "拨备覆盖率", "资本充足率", "成本收入比", "LCR"],
     "frameworks": ["RAROC", "信贷风控五要素", "资产负债管理", "压力测试"],
     "risks": ["信用风险", "流动性错配", "利率波动", "集中度", "网络安全与欺诈"],
     "rules": ["银行牌照与资本监管", "反洗钱/制裁", "个人数据保护", "消费者适当性"]},
    {"id": "insurance", "zh": "保险与再保险", "en": "Insurance & Reinsurance", "cat": "金融与专业服务",
     "kw": ["insurance", "insurer", "premium", "claims", "underwriting", "loss ratio", "reinsurance", "actuary",
            "保险", "保费", "理赔", "承保", "赔付率", "再保险", "精算",
            "страхование", "полис", "выплата"],
     "chain": ["产品设计", "渠道获客", "核保", "理赔", "投资与再保"],
     "kpis": ["综合成本率", "赔付率", "续保率", "费用率", "准备金充足率", "投资收益率"],
     "frameworks": ["承保盈亏 = 保费 - 赔付 - 费用", "精算定价", "偿付能力", "渠道利润"],
     "risks": ["巨灾与逆选择", "定价不足", "渠道费用高", "准备金不足", "投资波动"],
     "rules": ["保险牌照与偿付能力", "产品备案", "销售适当性与反误导", "反欺诈"]},
    {"id": "asset_fintech", "zh": "资管与金融科技", "en": "Asset Management & Fintech", "cat": "金融与专业服务",
     "kw": ["asset management", "fund", "wealth", "fintech", "payment", "brokerage", "aum", "robo", "lending", "wallet",
            "资管", "基金", "财富管理", "支付", "金融科技", "券商", "资产管理",
            "инвестиции", "финтех", "платежи", "управление активами"],
     "chain": ["产品/策略", "募集渠道", "交易与托管", "风控合规", "客户服务"],
     "kpis": ["AUM", "管理费率", "资金净流入", "客户留存", "支付通道成本", "合规差错率"],
     "frameworks": ["AUM×费率", "客户分层", "产品适当性", "支付单位经济"],
     "risks": ["市场回撤", "监管牌照", "客户适当性", "反洗钱", "系统与技术故障"],
     "rules": ["资管/支付牌照", "投资者适当性", "反洗钱与制裁", "跨境资金与外汇"]},
    {"id": "professional_services", "zh": "咨询与专业服务", "en": "Consulting & Professional Services", "cat": "金融与专业服务",
     "kw": ["consulting", "advisory", "audit", "accounting", "legal", "agency", "utilization", "billable", "engagement",
            "咨询", "专业服务", "审计", "会计", "律所", "交付", "人效", "项目制",
            "консалтинг", "аудит", "юридические", "услуги"],
     "chain": ["获客/品牌", "方案", "项目交付", "质量管理", "续约与转介绍"],
     "kpis": ["利用率", "人均创收", "项目毛利率", "回款周期", "客户续约", "交付周期"],
     "frameworks": ["人天定价", "项目 WBS 与里程碑", "金字塔交付", "客户生命周期价值"],
     "risks": ["关键人依赖", "范围蔓延", "回款慢", "合规与独立性", "知识不沉淀"],
     "rules": ["执业资质", "独立性/利益冲突", "数据与保密", "职业责任保险"]},
    {"id": "education", "zh": "教育与培训", "en": "Education & EdTech", "cat": "公共与文化",
     "kw": ["education", "school", "university", "training", "edtech", "student", "curriculum", "enrollment", "teacher",
            "教育", "学校", "培训", "课程", "学生", "招生", "在线教育", "教师",
            "образование", "школа", "обучение", "студент"],
     "chain": ["内容研发", "招生", "教学交付", "评价认证", "就业/校友"],
     "kpis": ["获客成本", "续费率", "完课率", "师生比", "就业率", "单生毛利"],
     "frameworks": ["LTV/CAC", "课程漏斗", "学习效果评估", "师资供给模型"],
     "risks": ["政策与资质", "退费纠纷", "师资流失", "完课率下降", "内容同质化"],
     "rules": ["办学许可", "预收费监管", "未成年人保护", "广告与承诺合规"]},
    {"id": "media_gaming", "zh": "媒体内容与游戏", "en": "Media, Entertainment & Gaming", "cat": "公共与文化",
     "kw": ["media", "entertainment", "gaming", "game", "streaming", "content", "advertising", "subscription", "ip", "esports",
            "媒体", "娱乐", "游戏", "内容", "流媒体", "广告", "版权", "ip", "电竞",
            "медиа", "игры", "контент", "стриминг"],
     "chain": ["IP/创意", "制作", "发行/平台", "变现", "社区运营"],
     "kpis": ["DAU/MAU", "ARPU", "留存", "内容成本率", "广告填充率", "获客成本"],
     "frameworks": ["内容生命周期", "免费-广告-内购模型", "IP 改编漏斗", "社区飞轮"],
     "risks": ["内容失败率高", "版权与审查", "未成年保护", "买量成本", "爆款依赖"],
     "rules": ["版权与许可", "未成年人保护/防沉迷", "内容审核", "广告合规"]},
    {"id": "public_ngo", "zh": "公共部门与非营利", "en": "Public Sector & NGO", "cat": "公共与文化",
     "kw": ["government", "public sector", "ngo", "nonprofit", "procurement", "policy", "grant", "subsidy", "public service",
            "政府", "公共部门", "非营利", "公益", "政府采购", "政策", "拨款", "公共服务",
            "государство", "госзакупки", "нко", "политика"],
     "chain": ["政策/预算", "采购/招标", "项目执行", "监督评估", "公开披露"],
     "kpis": ["预算执行率", "服务覆盖率", "人均成本", "项目达标率", "透明度/审计问题数"],
     "frameworks": ["逻辑模型", "结果导向预算", "政府采购流程", "利益相关方分析"],
     "risks": ["预算变动", "采购合规", "执行能力", "数据不透明", "舆情与问责"],
     "rules": ["公共采购与招投标", "预算与审计", "信息公开", "反腐败与利益冲突"]},
    {"id": "sports_fitness", "zh": "体育与健身", "en": "Sports & Fitness", "cat": "公共与文化",
     "kw": ["sports", "fitness", "gym", "club", "league", "event", "membership", "ticket", "athlete", "venue",
            "体育", "健身", "俱乐部", "赛事", "会员", "场馆", "门票", "运动",
            "спорт", "фитнес", "клуб", "турнир"],
     "chain": ["场馆/赛事 IP", "培训", "器材服饰", "会员/票务", "转播与赞助"],
     "kpis": ["会员续费", "到场率", "坪效", "票务收入", "赞助收入", "获客成本"],
     "frameworks": ["单店/场馆模型", "会员生命周期", "赛事经济", "赞助激活"],
     "risks": ["房租与人力", "续费率低", "安全与保险", "赛事天气/档期", "版权成本"],
     "rules": ["场馆消防与安全", "预付卡/会员资金", "赛事审批", "未成年人培训资质"]},
]

_EXPERTS: list[dict[str, Any]] = []
for _raw in _EXPERTS_RAW:
    _e = dict(_raw)
    _e["regions"] = ["GLOBAL"]
    _EXPERTS.append(_e)


def _tokens(text: str) -> set[str]:
    low = str(text or "").lower()
    words = set(re.findall(r"[a-z][a-z0-9+#.-]{1,}|[а-яё][а-яё0-9-]{1,}", low))
    cjk = "".join(re.findall(r"[\u4e00-\u9fff]+", low))
    bigrams = {cjk[i:i + 2] for i in range(max(0, len(cjk) - 1))}
    return words | bigrams | ({cjk} if 1 < len(cjk) <= 4 else set())


def _expert_tokens(e: dict[str, Any]) -> set[str]:
    blob = " ".join([e["zh"], e["en"], " ".join(e["kw"]), " ".join(e["chain"]), " ".join(e["kpis"]),
                     " ".join(e["frameworks"]), " ".join(e["risks"])])
    return _tokens(blob)


_EXPERT_TOKEN_SETS = [_expert_tokens(e) for e in _EXPERTS]


def detect_region(country: str = "") -> str:
    """把国家/地区文本映射到标准地区码；无法识别返回 GLOBAL。"""
    q = str(country or "").lower().strip()
    if not q:
        return "GLOBAL"
    if q in REGION_ALIASES:
        return q
    for code, names in REGION_ALIASES.items():
        if any(n in q or q in n for n in names):
            return code
    return "GLOBAL"


def list_industries(category: str = "") -> list[dict[str, Any]]:
    out = []
    for e in _EXPERTS:
        if category and category not in e["cat"]:
            continue
        out.append({"id": e["id"], "zh": e["zh"], "en": e["en"], "category": e["cat"]})
    return out


def industry_matrix() -> np.ndarray:
    """行业-关键词二值矩阵，供主核批量检索/路由。"""
    vocab = sorted({t for ts in _EXPERT_TOKEN_SETS for t in ts})
    idx = {t: i for i, t in enumerate(vocab)}
    mat = np.zeros((len(_EXPERTS), len(vocab)), dtype=np.float32)
    for r, ts in enumerate(_EXPERT_TOKEN_SETS):
        for t in ts:
            mat[r, idx[t]] = 1.0
    # L2 归一化，便于余弦相似度
    norms = np.linalg.norm(mat, axis=1, keepdims=True)
    return mat / np.maximum(norms, 1e-6)


def rank_industries(query: str, *, top_k: int = 5, country: str = "") -> list[dict[str, Any]]:
    """用 ndarray 向量相似度给行业排序，支持地区加权。"""
    q_tokens = _tokens(query)
    if not q_tokens:
        return []
    vocab = sorted({t for ts in _EXPERT_TOKEN_SETS for t in ts})
    idx = {t: i for i, t in enumerate(vocab)}
    mat = industry_matrix()
    qv = np.zeros((len(vocab),), dtype=np.float32)
    for t in q_tokens:
        if t in idx:
            qv[idx[t]] = 1.0
    qn = float(np.linalg.norm(qv))
    if qn <= 0:
        return []
    scores = mat @ (qv / qn)
    # 关键词精确命中加权
    for r, e in enumerate(_EXPERTS):
        exact = sum(1 for kw in e["kw"] if kw.lower() in str(query).lower() or kw in str(query))
        scores[r] += 0.08 * min(3, exact)
        if country:
            reg = detect_region(country)
            if reg in e.get("regions", []):
                scores[r] += 0.03
    order = np.argsort(-scores)[:max(1, int(top_k))]
    out = []
    for i in order:
        if scores[int(i)] <= 0:
            continue
        e = _EXPERTS[int(i)]
        out.append({"id": e["id"], "zh": e["zh"], "en": e["en"], "category": e["cat"],
                    "score": round(float(scores[int(i)]), 4)})
    return out


def industry_profile(industry_id: str) -> dict[str, Any]:
    e = next((x for x in _EXPERTS if x["id"] == industry_id), None)
    if e is None:
        raise KeyError(f"未知行业：{industry_id}")
    return {k: (list(v) if isinstance(v, list) else v) for k, v in e.items()}


def _region_brief(country: str) -> dict[str, Any]:
    code = detect_region(country)
    info = REGION_NOTES[code]
    return {"country": country or "GLOBAL", "region": code, "name": info["name"], "focus": list(info["focus"])}


def expert_brief(query: str, *, country: str = "", task: str = "analysis", depth: str = "standard") -> dict[str, Any]:
    """面对一个全球行业问题，给出主专家、分析框架、关键问题、KPI 与证据清单。"""
    query = str(query or "").strip()
    if not query:
        raise ValueError("query 不能为空")
    ranked = rank_industries(query, top_k=3, country=country)
    if not ranked:
        ranked = [{"id": "professional_services", "zh": "咨询与专业服务", "en": "Consulting & Professional Services",
                   "category": "金融与专业服务", "score": 0.0}]
    lead = industry_profile(ranked[0]["id"])
    region = _region_brief(country)
    depth = str(depth or "standard").lower()
    steps = [
        "复述问题与决策目标：要做什么决策、时间范围、成功标准是什么。",
        "拆价值链与利润池：从上游到终端，哪一环创造价值、谁掌握定价权。",
        "量化市场与单位经济：规模、增速、毛利、获客/交付成本；所有数字标注来源与日期。",
        "竞争与替代：直接对手、替代方案、进入壁垒与客户转换成本。",
        "供给与约束：产能、关键原料、人才、渠道、基础设施瓶颈。",
        "政策与合规：牌照、税务、进出口/制裁、数据与环保要求。",
        "情景与风险：基准/乐观/悲观三种情景，列触发条件与应对。",
        "落地路线：0-90 天验证动作、负责人、指标与停止条件。",
    ]
    if depth == "deep":
        steps.insert(3, "客户访谈/渠道访谈提纲：验证需求真伪、预算归属与采购流程。")
        steps.insert(6, "敏感性分析：对价格、销量、成本、汇率做 ±20% 压力测试。")
    key_questions = [
        f"{lead['zh']}的核心价值链环节与利润池在哪里？",
        "目标客户是谁、预算从哪来、现有替代方案是什么？",
        "进入该市场/行业必须跨过的资质、渠道与规模门槛是什么？",
        f"最关键的 3 个 KPI（{', '.join(lead['kpis'][:3])}）当前水平和改进空间？",
        f"在{region['name']}市场，哪些政策、支付、物流与本地化因素会改变结论？" if country else
        "不同区域市场的监管、渠道与支付差异如何影响结论？",
    ]
    evidence = [
        "行业规模/增速/份额：优先官方统计、行业协会、上市公司年报，标明年份与口径。",
        "公司数据：财报、招股书、公告；区分事实、公司口径与管理层预测。",
        "价格与成本：至少两个独立渠道交叉验证；标明税/运费/折扣口径。",
        "法规与准入：查现行官方发布与生效日期，避免引用过期或二手解读。",
        "专家访谈：记录岗位、样本量与利益冲突，不把个别观点当行业结论。",
        "缺数据时写“未知/待核实”，不得编造精确数字或来源。",
    ]
    system_prompt = (
        f"你是深耕「{lead['zh']}」的全球行业专家，同时熟悉{region['name']}市场。"
        f"分析时必须覆盖价值链、单位经济、竞争/替代、监管与执行风险；"
        f"围绕 KPI（{', '.join(lead['kpis'][:4])}）给可验证指标；"
        "先给结论与假设，再给依据和反例；不编造实时数据、法规条文或来源。"
    )
    return {
        "ok": True, "version": VERSION, "query": query, "country": country or "GLOBAL",
        "task": task, "depth": depth, "matched": ranked,
        "lead_expert": {"id": lead["id"], "zh": lead["zh"], "en": lead["en"], "category": lead["cat"]},
        "region": region,
        "value_chain": lead["chain"], "kpis": lead["kpis"], "frameworks": lead["frameworks"],
        "risks": lead["risks"], "rules": lead["rules"], "analysis_steps": steps,
        "key_questions": key_questions, "evidence_checklist": evidence,
        "honesty_rule": "实时市场数据、法规与竞品数字必须查证；无法查证就标注未知，不得虚构。",
        "system_prompt": system_prompt,
    }


def expert_panel(query: str, *, top_k: int = 3, country: str = "") -> dict[str, Any]:
    """为复合问题组建跨行业专家小组，并给出分工。"""
    ranked = rank_industries(query, top_k=max(top_k, 1), country=country)
    if not ranked:
        ranked = [{"id": "professional_services", "zh": "咨询与专业服务", "en": "Consulting & Professional Services",
                   "category": "金融与专业服务", "score": 0.0}]
    panel = []
    seen_cats: set[str] = set()
    for r in ranked:
        e = industry_profile(r["id"])
        role = "主专家" if not panel else ("跨行业顾问" if e["cat"] not in seen_cats else "同领域复核")
        panel.append({"industry": e["zh"], "expert_id": e["id"], "category": e["cat"], "score": r["score"],
                      "role": role,
                      "focus": f"从{e['zh']}视角检查：{', '.join(e['frameworks'][:2])}；重点指标：{', '.join(e['kpis'][:2])}"})
        seen_cats.add(e["cat"])
    return {"ok": True, "query": query, "country": country or "GLOBAL", "panel": panel,
            "chair": panel[0]["industry"], "division_rule": "主专家先给结论与假设；其他专家只补充本行业特有约束、反例与风险。"}


def status() -> dict[str, Any]:
    cats = sorted({e["cat"] for e in _EXPERTS})
    return {"ok": True, "version": VERSION, "module": "amika_ng.selfmodel.industry_experts",
            "industries": len(_EXPERTS), "categories": cats, "regions": sorted(REGION_NOTES.keys()),
            "capabilities": ["rank_industries", "industry_profile", "expert_brief", "expert_panel", "list_industries"]}