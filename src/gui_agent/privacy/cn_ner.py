"""Lightweight local Chinese UI PII detector (#4A) targeting unprefixed free-text entities.

Combines zero-dependency contextual Chinese lexical patterns (role prefixes, common surnames
followed by action verbs, spaced/hyphenated CN phone variants, and street addresses) with an
optional lazy-loaded Hugging Face token-classification NER adapter (`TransformerNERDetector`).

Design rule: NEVER hard-code synthetic benchmark literals; use general Chinese linguistic cues
and validate Precision / Recall / False Positive Rate on an independent hold-out test set.
"""

from __future__ import annotations

import re

from gui_agent.privacy.detectors import CompositePIIDetector, PIIDetector, RegexPIIDetector, resolve_overlaps
from gui_agent.schemas import PIIMatch


# High-frequency Chinese surnames (common subset covering the vast majority of names)
_SURNAMES = (
    "王李张刘陈杨黄赵吴周徐孙马朱胡郭何高林罗郑梁谢宋唐许韩冯邓曹彭曾萧田董袁潘于蒋蔡余杜叶程苏魏吕丁任沈姚卢姜崔钟谭陆汪范金石廖贾夏韦付方白邹孟熊秦邱江尹薛闫段雷侯龙史陶黎贺顾毛郝龚邵万钱严覃武戴莫孔向汤"
)

# Action verbs / temporal cues commonly immediately following a bare Chinese person name in notes
_FOLLOW_VERBS = (
    "催促|提交|复查|复诊|回电|申请|报销|确认|签收|登记|联系|来电|预约|住院|出院|反馈|反映|咨询|投诉|要求|已于|将于|本周|下周|明天|今天|昨日|需"
)

# Additional general temporal / modal / business-noun boundaries safe after an explicit role prefix
_ROLE_BOUNDARIES = (
    f"{_FOLLOW_VERBS}|明日|今日|后日|昨日|本月|下月|上月|近期|稍后|随后|刚刚|正在|已经|需要|待|拟|请|将|已|"
    "差旅|住宿|交通|餐饮|发票|单据|收据|账单|报销|材料|资料|合同|工单|订单|费用|明细|凭证|病历|报告|记录|随访|核对|审批|审核"
)

# Explicit role markers without colon punctuation (e.g. "客户林某甲", "受试者张伟下周复查", "报销人陈小明差旅发票")
_ROLE_NAME_RE = re.compile(
    rf"(?:客户|受试者|患者|报销人|申请人|访客|收件人|经办人|员工|家属|会员|用户|当事人)\s*([{_SURNAMES}][\u4e00-\u9fa5]{{1,3}}?)(?=(?:{_ROLE_BOUNDARIES})|[，。,.;；\s]|$)"
)

# Bare surname + 1-2 chars followed directly by an action/follow-up cue (avoid UI verb collisions)
_VERB_BOUND_NAME_RE = re.compile(
    rf"(?<![\u4e00-\u9fa5])([{_SURNAMES}][\u4e00-\u9fa5]{{1,2}})(?=(?:{_FOLLOW_VERBS}))"
)

# Spaced/hyphenated Chinese mobile phone variants omitted by compact regex (e.g. "138 0013 8000", "138-0013-8000")
_SPACED_PHONE_RE = re.compile(r"(?<!\d)(?:\+?86[- ]?)?1[3-9]\d[-\s]\d{4}[-\s]\d{4}(?!\d)")

# Chinese residential / street address cues
_CN_ADDR_RE = re.compile(
    r"[\u4e00-\u9fa5]{2,6}(?:省|市|区|县)[\u4e00-\u9fa50-9A-Za-z\-]{2,18}(?:路|街|巷|号|栋|室|小区|苑)"
)

# Common UI non-name stopwords to guard precision against false positives
_UI_STOPWORDS = {
    "王牌", "高危", "高级", "高光", "白名", "白色", "金卡", "金融", "金额",
    "黄灯", "陈列", "方框", "方案", "方向", "林荫", "马路", "马上", "谢绝",
    "毛病", "石材", "田地", "于今", "丁点", "任一", "任何", "任务", "向导",
    "唐突", "段位", "范围", "范例", "常规", "严禁", "严重", "万一", "陆地",
    "雷同", "胡乱", "叶面", "叶轮", "苏醒", "丁字", "白名单",
}


class ChineseContextualPIIDetector(PIIDetector):
    """Zero-dependency on-device contextual detector for unprefixed Chinese UI PII."""

    def detect(self, text: str) -> list[PIIMatch]:
        if not text:
            return []
        matches: list[PIIMatch] = []

        for rx, entity_type, conf, grp in (
            (_ROLE_NAME_RE, "PERSON_NAME", 0.86, 1),
            (_VERB_BOUND_NAME_RE, "PERSON_NAME", 0.72, 1),
            (_SPACED_PHONE_RE, "PHONE_CN", 0.93, 0),
            (_CN_ADDR_RE, "ADDRESS_CN", 0.80, 0),
        ):
            for m in rx.finditer(text):
                span = m.group(grp)
                if not span:
                    continue
                if entity_type == "PERSON_NAME" and span in _UI_STOPWORDS:
                    continue
                s, e = m.span(grp)
                matches.append(
                    PIIMatch(
                        entity_type=entity_type,
                        text=span,
                        start=s,
                        end=e,
                        confidence=conf,
                        source="cn_contextual",
                    )
                )
        return resolve_overlaps(matches)


class TransformerNERDetector(PIIDetector):
    """Optional lazy-loaded Hugging Face NER adapter (e.g. CLUENER / screenpipe/pii-redactor).

    Not imported unless explicitly instantiated with a local/remote model ID.
    """

    def __init__(self, model_id: str, min_confidence: float = 0.65) -> None:
        self.model_id = model_id
        self.min_confidence = min_confidence
        self._pipe = None

    def _get_pipe(self):
        if self._pipe is None:
            try:
                from transformers import pipeline  # type: ignore
            except ImportError as exc:
                raise RuntimeError("TransformerNERDetector requires `transformers`.") from exc
            self._pipe = pipeline(
                "token-classification",
                model=self.model_id,
                aggregation_strategy="simple",
            )
        return self._pipe

    def detect(self, text: str) -> list[PIIMatch]:
        if not text:
            return []
        pipe = self._get_pipe()
        out: list[PIIMatch] = []
        for ent in pipe(text):
            score = float(ent.get("score", 0.0))
            if score < self.min_confidence:
                continue
            label = str(ent.get("entity_group", "PII")).upper()
            mapped = "PERSON_NAME" if label in {"PER", "PERSON", "NAME"} else (
                "ADDRESS_CN" if label in {"LOC", "ADDRESS", "ADDR"} else label
            )
            start, end = int(ent["start"]), int(ent["end"])
            if end > start:
                out.append(
                    PIIMatch(
                        entity_type=mapped,
                        text=text[start:end],
                        start=start,
                        end=end,
                        confidence=score,
                        source="transformer_ner",
                    )
                )
        return resolve_overlaps(out)


def build_detector(name: str = "regex") -> PIIDetector:
    """Instantiate a configured local PII detector by name (`regex` | `composite_cn`)."""
    norm = (name or "regex").strip().lower()
    if norm == "regex":
        return RegexPIIDetector()
    if norm in {"composite_cn", "composite"}:
        return CompositePIIDetector([RegexPIIDetector(), ChineseContextualPIIDetector()])
    raise ValueError(f"Unknown PII detector: {name!r} (expected 'regex' or 'composite_cn')")
