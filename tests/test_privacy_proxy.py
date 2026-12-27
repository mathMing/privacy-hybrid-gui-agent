from __future__ import annotations

import io

from PIL import Image

from gui_agent.perception.mock import build_synthetic_crm_state
from gui_agent.privacy.detectors import RegexPIIDetector
from gui_agent.privacy.proxy import LocalPrivacyProxy
from gui_agent.privacy.vault import PrivacyVault
from gui_agent.schemas import Action, ActionType, PrivacyMode, UIElement


def test_regex_detector_finds_chinese_and_english_pii() -> None:
    det = RegexPIIDetector()
    text = (
        "姓名: 张三 手机 13800138000 邮箱 alice.demo@example.invalid "
        "身份证 110101199001011234 key sk-demoFakeKey0000000000000000 金额 ¥1,280.50"
    )
    types = {m.entity_type for m in det.detect(text)}
    assert {"PERSON_NAME", "PHONE_CN", "EMAIL", "CN_ID", "API_KEY", "AMOUNT_CNY"}.issubset(types)


def test_vault_is_consistent_and_reversible() -> None:
    vault = PrivacyVault(session_salt="test-salt")
    t1 = vault.tokenize("EMAIL", "alice.demo@example.invalid")
    t2 = vault.tokenize("EMAIL", "alice.demo@example.invalid")
    assert t1 == t2
    assert t1.startswith("EMAIL#")
    assert vault.resolve_text(f"Send to {t1}") == "Send to alice.demo@example.invalid"
    assert "EMAIL" in vault.contains_raw_value("raw: alice.demo@example.invalid")
    assert vault.contains_raw_value(t1) == []


def test_proxy_placeholder_sanitizes_ui_and_screenshot_and_resolves_action() -> None:
    state = build_synthetic_crm_state()
    proxy = LocalPrivacyProxy(mode=PrivacyMode.PLACEHOLDER)
    san = proxy.sanitize(state)

    summary = san.to_prompt_summary()
    assert "13800138000" not in summary
    assert "alice.demo@example.invalid" not in summary
    assert "110101199001011234" not in summary
    assert "sk-demoFakeKey0000000000000000" not in summary
    assert len(san.redactions) >= 4
    assert san.screenshot_png is not None
    assert san.screenshot_png != state.screenshot_png

    # Verify visual pixels inside a redacted box were actually changed
    with Image.open(io.BytesIO(state.screenshot_png)) as raw_img, Image.open(
        io.BytesIO(san.screenshot_png)
    ) as san_img:
        assert raw_img.getpixel((60, 100)) != san_img.getpixel((60, 100))

    # Action referencing placeholder resolves back in memory, while audit dict stays sanitized
    email_rec = next(r for r in san.redactions if r.entity_type == "EMAIL")
    planned = Action(ActionType.TYPE_TEXT, target_element_id="e4", text=email_rec.placeholder)
    resolved = proxy.resolve_action(planned)
    assert resolved.text == "alice.demo@example.invalid"
    audit_dict = proxy.sanitize_for_audit(resolved)
    assert "alice.demo@example.invalid" not in str(audit_dict)


def test_proxy_masks_password_field_even_without_regex_match() -> None:
    state = build_synthetic_crm_state()
    state.elements.append(
        UIElement(
            element_id="pwd1",
            control_type="Edit",
            name="Login Secret",
            value="shortpw",
            bbox=(10, 10, 120, 40),
            is_password=True,
        )
    )
    proxy = LocalPrivacyProxy(mode=PrivacyMode.PLACEHOLDER)
    san = proxy.sanitize(state)
    assert "shortpw" not in san.to_prompt_summary()
