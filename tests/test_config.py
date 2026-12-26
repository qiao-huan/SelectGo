from __future__ import annotations

import json

from selectgo.config import (
    DEFAULT_EXPLAIN_PROMPT,
    DEFAULT_TRANSLATE_PROMPT,
    LEGACY_DEFAULT_EXPLAIN_PROMPT,
    LEGACY_DEFAULT_TRANSLATE_PROMPT,
    ROLE_CHAT,
    ROLE_TRANSLATE,
    ApiProfile,
    AppConfig,
    ConfigStore,
    DisplayConfig,
    ProtectionConfig,
    RuleConfig,
    default_config,
    parse_glossary_text,
)
from selectgo.features import FEATURES


def test_default_config_has_two_features_and_demo_rules() -> None:
    cfg = default_config()
    assert set(cfg.features) == {"translate", "explain"}
    assert cfg.features["translate"].enabled is True
    assert cfg.features["translate"].prompt == DEFAULT_TRANSLATE_PROMPT
    assert cfg.features["explain"].prompt == DEFAULT_EXPLAIN_PROMPT
    assert len(cfg.rules) == 2
    assert cfg.rules[0].enabled is True
    assert cfg.rules[1].enabled is False
    assert cfg.selection.enabled is True
    assert len(cfg.api_profiles) == 1
    assert cfg.active_profile().id == "default"
    assert cfg.active_profile().base_url.startswith("https://api.deepseek.com")
    assert cfg.active_api_id == "default"
    assert cfg.role_api_ids == {ROLE_TRANSLATE: "", ROLE_CHAT: ""}
    assert cfg.autostart is True  # 默认开机静默自启
    assert cfg.display == DisplayConfig(paragraphs=True, bold_keywords=True)


def test_roundtrip_multiple_profiles_roles_and_display(tmp_path) -> None:
    store = ConfigStore(tmp_path / "config.json")
    cfg = default_config()
    primary = cfg.active_profile()
    primary.base_url = "https://example.com/v1"
    primary.api_key = "sk-test-123"
    primary.model = "demo-model"
    primary.timeout = 66
    second = ApiProfile(
        id="kimi",
        name="Kimi 问答",
        base_url="https://api.moonshot.cn/v1",
        api_key="sk-kimi",
        model="kimi-k2",
        timeout=77,
    )
    cfg.api_profiles.append(second)
    cfg.role_api_ids[ROLE_CHAT] = "kimi"
    cfg.role_api_ids[ROLE_TRANSLATE] = "default"
    cfg.display = DisplayConfig(paragraphs=False, bold_keywords=False)
    cfg.target_language = "日本語"
    cfg.selection.enabled = False
    cfg.selection.max_chars = 8000
    cfg.protection.uppercase_non_sentence_start = False
    cfg.protection.hyphenated = False
    cfg.protection.glossary_enabled = False
    cfg.protection.glossary_inflections = False
    cfg.protection.glossary = ["cacheline", "pagetable", "LLM"]
    cfg.features["translate"].prompt = "把 {target_language} 翻译得优雅一点。"
    cfg.features["translate"].enabled = False
    cfg.features["explain"].prompt = "解释得简短一些。"
    cfg.rules.append(RuleConfig(id="custom", name="版本号", pattern=r"\bv\d+\.\d+\b", enabled=True))
    cfg.autostart = False

    store.save(cfg)
    loaded = store.load()

    assert loaded.to_dict() == cfg.to_dict()
    assert loaded.active_profile().timeout == 66
    assert [p.name for p in loaded.api_profiles] == [primary.name, "Kimi 问答"]
    assert loaded.active_profile().id == "default"
    assert loaded.role_api_ids == {ROLE_TRANSLATE: "default", ROLE_CHAT: "kimi"}
    assert loaded.profile_for_role(ROLE_TRANSLATE).model == "demo-model"
    assert loaded.profile_for_role(ROLE_CHAT).model == "kimi-k2"
    assert loaded.api_for_role(ROLE_CHAT).base_url == "https://api.moonshot.cn/v1"
    assert loaded.display == DisplayConfig(paragraphs=False, bold_keywords=False)
    assert loaded.target_language == "日本語"
    assert loaded.selection.enabled is False
    assert loaded.features["translate"].enabled is False
    assert loaded.rules[-1].pattern == r"\bv\d+\.\d+\b"
    assert loaded.autostart is False
    assert not (tmp_path / "config.json.tmp").exists()


def test_missing_file_returns_defaults(tmp_path) -> None:
    store = ConfigStore(tmp_path / "nope" / "config.json")
    assert not store.exists
    cfg = store.load()
    assert cfg.active_profile().base_url.startswith("https://api.deepseek.com")
    assert len(cfg.features) == len(FEATURES)
    assert cfg.autostart is True


def test_corrupt_file_is_quarantined_and_defaults_returned(tmp_path) -> None:
    path = tmp_path / "config.json"
    path.write_text("{ this is not json", encoding="utf-8")
    store = ConfigStore(path)
    cfg = store.load()
    assert cfg.active_profile().base_url.startswith("https://api.deepseek.com")
    assert not path.exists()
    backups = list(tmp_path.glob("config.corrupt-*.json"))
    assert len(backups) == 1
    assert backups[0].read_text(encoding="utf-8") == "{ this is not json"


def test_legacy_config_migrates_api_to_profile_and_enables_silent_autostart(tmp_path) -> None:
    path = tmp_path / "config.json"
    path.write_text(
        json.dumps(
            {
                "version": 1,
                "api": {
                    "base_url": "http://localhost:11434/v1",
                    "model": "qwen",
                    "api_key": "sk-old",
                    "timeout": 33,
                },
                "rules": [{"pattern": "X"}],
                "autostart": False,
            }
        ),
        encoding="utf-8",
    )
    cfg = ConfigStore(path).load()
    assert len(cfg.api_profiles) == 1
    profile = cfg.active_profile()
    assert profile.id == "default"
    assert profile.name == "默认配置"
    assert profile.base_url == "http://localhost:11434/v1"
    assert profile.model == "qwen"
    assert profile.api_key == "sk-old"
    assert profile.timeout == 33
    assert cfg.role_api_ids == {ROLE_TRANSLATE: "", ROLE_CHAT: ""}
    # v1 的 autostart 默认关闭，升级后自动开启静默自启（之后用户可手动关闭）
    assert cfg.autostart is True
    assert [r.pattern for r in cfg.rules] == ["X"]

    path.write_text(json.dumps({"api": {"model": "m"}}), encoding="utf-8")
    cfg2 = ConfigStore(path).load()
    assert cfg2.rules == []
    assert cfg2.autostart is True


def test_v2_config_keeps_user_disabled_autostart(tmp_path) -> None:
    data = default_config().to_dict()
    data["autostart"] = False
    path = tmp_path / "config.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    assert ConfigStore(path).load().autostart is False


def test_missing_feature_prompt_falls_back_to_default() -> None:
    data = default_config().to_dict()
    data["features"]["translate"]["prompt"] = "   "
    del data["features"]["explain"]
    cfg = AppConfig.from_dict(data)
    assert cfg.features["translate"].prompt == DEFAULT_TRANSLATE_PROMPT
    assert cfg.features["explain"].prompt == next(f for f in FEATURES if f.id == "explain").default_prompt
    assert cfg.protection.uppercase_non_sentence_start is True
    assert cfg.protection.hyphenated is True
    assert cfg.protection.glossary_enabled is True


def test_feature_config_is_not_shared_between_instances() -> None:
    a = default_config()
    b = a.clone()
    b.features["translate"].prompt = "changed"
    b.rules[0].pattern = "changed"
    assert a.features["translate"].prompt == DEFAULT_TRANSLATE_PROMPT
    assert a.rules[0].pattern != "changed"


def test_env_override_config_dir(tmp_path, monkeypatch) -> None:
    from selectgo.config import default_config_dir

    monkeypatch.setenv("SELECTGO_CONFIG_DIR", str(tmp_path))
    assert default_config_dir() == tmp_path


def test_default_protection_config_and_glossary() -> None:
    cfg = default_config()
    p = cfg.protection
    assert p.uppercase_non_sentence_start is True
    assert p.hyphenated is True
    assert p.glossary_enabled is True
    assert p.glossary_inflections is True
    assert p.glossary == [
        "token", "decode", "prefill", "fork", "LLM", "embedding", "agent",
        "agentic", "trace", "harness", "hypervisor", "guest", "host", "enclave", "prompt",
    ]


def test_legacy_config_without_protection_gets_smart_rules_on(tmp_path) -> None:
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"api": {"model": "m"}}), encoding="utf-8")
    cfg = ConfigStore(path).load()
    assert cfg.protection.uppercase_non_sentence_start is True
    assert cfg.protection.hyphenated is True
    assert cfg.protection.glossary_enabled is True
    assert cfg.protection.glossary[0] == "token"


def test_protection_glossary_from_string_or_dirty_list() -> None:
    assert parse_glossary_text("token, decode; LLM\nagent、token  `prefill`") == [
        "token", "decode", "LLM", "agent", "prefill",
    ]
    p = ProtectionConfig.from_dict({"glossary": "token, LLM\nAgent", "hyphenated": False})
    assert p.glossary == ["token", "LLM", "Agent"]
    assert p.hyphenated is False
    assert p.uppercase_non_sentence_start is True  # 缺失字段仍默认开启
    p2 = ProtectionConfig.from_dict({"glossary": ["agent", "  ", "agent", "tokens"], "glossary_enabled": False})
    assert p2.glossary == ["agent", "tokens"]
    assert p2.glossary_enabled is False
    # 显式空列表表示用户清空术语表，不应回填默认值
    p3 = ProtectionConfig.from_dict({"glossary": []})
    assert p3.glossary == []


def test_protection_glossary_is_deep_copied_by_clone() -> None:
    a = default_config()
    b = a.clone()
    b.protection.glossary.append("cacheline")
    assert "cacheline" not in a.protection.glossary


def test_profiles_and_roles_are_deep_copied_by_clone() -> None:
    a = default_config()
    a.api_profiles.append(
        ApiProfile(id="kimi", name="Kimi", base_url="https://api.moonshot.cn/v1", api_key="k", model="kimi-k2")
    )
    a.role_api_ids[ROLE_CHAT] = "kimi"
    b = a.clone()
    b.api_profiles[0].api_key = "changed"
    b.api_profiles[1].model = "changed"
    b.role_api_ids[ROLE_CHAT] = ""
    assert a.api_profiles[0].api_key == ""
    assert a.api_profiles[1].model == "kimi-k2"
    assert a.role_api_ids[ROLE_CHAT] == "kimi"


def test_old_default_translate_prompt_is_migrated_but_custom_is_kept() -> None:
    old = default_config().to_dict()
    old["features"]["translate"]["prompt"] = LEGACY_DEFAULT_TRANSLATE_PROMPT
    old["features"]["explain"]["prompt"] = "我的自定义解释提示词"
    old.pop("protection", None)
    cfg = AppConfig.from_dict(old)
    assert cfg.features["translate"].prompt == DEFAULT_TRANSLATE_PROMPT
    assert cfg.features["explain"].prompt == "我的自定义解释提示词"
    # 旧配置缺少 protection 时，新内置规则自动开启
    assert cfg.protection.uppercase_non_sentence_start is True
    assert cfg.protection.hyphenated is True
    assert cfg.protection.glossary == ProtectionConfig().glossary

    custom = default_config().to_dict()
    custom["features"]["translate"]["prompt"] = "只翻译成{target_language}，保留原文换行。"
    cfg2 = AppConfig.from_dict(custom)
    assert cfg2.features["translate"].prompt == "只翻译成{target_language}，保留原文换行。"


def test_old_explain_prompt_is_migrated_but_custom_is_kept() -> None:
    old = default_config().to_dict()
    old["features"]["explain"]["prompt"] = LEGACY_DEFAULT_EXPLAIN_PROMPT
    cfg = AppConfig.from_dict(old)
    assert cfg.features["explain"].prompt == DEFAULT_EXPLAIN_PROMPT
    assert "继续追问" in cfg.features["explain"].prompt

    custom = default_config().to_dict()
    custom["features"]["explain"]["prompt"] = "只讲三点。"
    assert AppConfig.from_dict(custom).features["explain"].prompt == "只讲三点。"


def test_profile_sanitization_and_role_fallback() -> None:
    data = default_config().to_dict()
    data["api_profiles"] = [
        {"id": "a", "name": "A", "base_url": "https://a.example/v1", "model": "ma", "api_key": "ka"},
        {"id": "a", "name": "重复 ID", "base_url": "https://b.example/v1", "model": "mb", "api_key": "kb"},
        {"id": "c", "name": "", "base_url": "https://c.example/v1", "model": "mc", "timeout": 9999},
    ]
    data["active_api_id"] = "missing"
    data["role_api_ids"] = {ROLE_TRANSLATE: "missing", ROLE_CHAT: "c"}
    cfg = AppConfig.from_dict(data)
    assert len(cfg.api_profiles) == 3
    assert len({p.id for p in cfg.api_profiles}) == 3  # 重复 ID 被重新分配
    assert cfg.active_api_id == "a"
    assert cfg.active_profile().name == "A"
    assert cfg.profile_for_role(ROLE_TRANSLATE).id == "a"  # 无效分配回退到当前启用
    assert cfg.profile_for_role(ROLE_CHAT).id == "c"
    assert cfg.profile_by_id("c").name == "未命名配置"
    assert cfg.profile_by_id("c").timeout == 180

    # 角色分配缺失或为空时跟随当前启用配置
    data2 = default_config().to_dict()
    cfg2 = AppConfig.from_dict(data2)
    assert cfg2.profile_for_role(ROLE_CHAT).id == cfg2.active_api_id
    assert cfg2.api_for_role(ROLE_CHAT).model == cfg2.active_profile().model


def test_protection_method_defaults_to_mask_and_roundtrips(tmp_path) -> None:
    from selectgo.config import METHOD_ANNOTATE, METHOD_MASK, normalize_protection_method

    cfg = default_config()
    assert cfg.protection.method == METHOD_MASK
    assert normalize_protection_method(None) == METHOD_MASK
    assert normalize_protection_method("annotate") == METHOD_ANNOTATE
    assert normalize_protection_method("ANNOTATE") == METHOD_ANNOTATE
    assert normalize_protection_method("unknown") == METHOD_MASK

    cfg.protection.method = METHOD_ANNOTATE
    store = ConfigStore(tmp_path / "c.json")
    store.save(cfg)
    loaded = store.load()
    assert loaded.protection.method == METHOD_ANNOTATE

    clone = cfg.clone()
    clone.protection.method = METHOD_MASK
    assert cfg.protection.method == METHOD_ANNOTATE

    # 旧配置缺少 method、或值非法时，均回退为“屏蔽词方法”
    data = json.loads((tmp_path / "c.json").read_text(encoding="utf-8"))
    data["protection"].pop("method", None)
    assert AppConfig.from_dict(data).protection.method == METHOD_MASK
    data["protection"]["method"] = "bogus"
    assert AppConfig.from_dict(data).protection.method == METHOD_MASK
    legacy = {"version": 1, "api": {"model": "m"}}
    assert AppConfig.from_dict(legacy).protection.method == METHOD_MASK


def test_context_count_defaults_clamps_and_roundtrips(tmp_path) -> None:
    from selectgo.config import DEFAULT_CONTEXT_COUNT, MAX_CONTEXT_COUNT, normalize_context_count

    cfg = default_config()
    assert cfg.context_count == DEFAULT_CONTEXT_COUNT == 3
    assert normalize_context_count(-2) == 0
    assert normalize_context_count(None) == 3
    assert normalize_context_count("abc") == 3
    assert normalize_context_count(999) == MAX_CONTEXT_COUNT

    cfg.context_count = 0
    store = ConfigStore(tmp_path / "ctx.json")
    store.save(cfg)
    assert store.load().context_count == 0
    raw = json.loads((tmp_path / "ctx.json").read_text(encoding="utf-8"))
    assert raw["context_count"] == 0

    raw.pop("context_count")
    assert AppConfig.from_dict(raw).context_count == 3
    raw["context_count"] = -9
    assert AppConfig.from_dict(raw).context_count == 0
    raw["context_count"] = "7"
    assert AppConfig.from_dict(raw).context_count == 7
    raw["context_count"] = 500
    assert AppConfig.from_dict(raw).context_count == MAX_CONTEXT_COUNT

    cfg.context_count = 5
    clone = cfg.clone()
    clone.context_count = 1
    assert cfg.context_count == 5
    direct = AppConfig(context_count=99)
    assert direct.context_count == MAX_CONTEXT_COUNT


def test_toolbar_timeout_defaults_clamps_and_roundtrips(tmp_path) -> None:
    from selectgo.config import (
        DEFAULT_TOOLBAR_TIMEOUT,
        MAX_TOOLBAR_TIMEOUT,
        normalize_toolbar_timeout,
    )

    cfg = default_config()
    assert cfg.selection.toolbar_timeout == DEFAULT_TOOLBAR_TIMEOUT == 3
    assert MAX_TOOLBAR_TIMEOUT == 30
    assert normalize_toolbar_timeout(-1) == 0
    assert normalize_toolbar_timeout(None) == 3
    assert normalize_toolbar_timeout("abc") == 3
    assert normalize_toolbar_timeout("8") == 8
    assert normalize_toolbar_timeout(999) == MAX_TOOLBAR_TIMEOUT

    cfg.selection.toolbar_timeout = 0
    store = ConfigStore(tmp_path / "toolbar_timeout.json")
    store.save(cfg)
    assert store.load().selection.toolbar_timeout == 0
    raw = json.loads((tmp_path / "toolbar_timeout.json").read_text(encoding="utf-8"))
    assert raw["selection"]["toolbar_timeout"] == 0

    raw["selection"].pop("toolbar_timeout")
    assert AppConfig.from_dict(raw).selection.toolbar_timeout == 3
    raw["selection"]["toolbar_timeout"] = -5
    assert AppConfig.from_dict(raw).selection.toolbar_timeout == 0
    raw["selection"]["toolbar_timeout"] = "8"
    assert AppConfig.from_dict(raw).selection.toolbar_timeout == 8
    raw["selection"]["toolbar_timeout"] = 100
    assert AppConfig.from_dict(raw).selection.toolbar_timeout == MAX_TOOLBAR_TIMEOUT


def test_legacy_huayi_config_is_loaded_when_new_config_missing(tmp_path, monkeypatch) -> None:
    """从旧版 划译/HuaYi 升级：新目录还没有配置时自动读取 %APPDATA%/HuaYi/config.json。"""
    from selectgo.config import ConfigStore, default_config_dir, legacy_config_dir

    monkeypatch.delenv("SELECTGO_CONFIG_DIR", raising=False)
    monkeypatch.setenv("APPDATA", str(tmp_path))
    assert default_config_dir() == tmp_path / "SelectGo"
    assert legacy_config_dir() == tmp_path / "HuaYi"

    old_cfg = default_config()
    old_cfg.api_profiles[0].api_key = "sk-legacy-key"
    old_cfg.target_language = "日本語"
    legacy_dir = tmp_path / "HuaYi"
    legacy_dir.mkdir()
    (legacy_dir / "config.json").write_text(
        json.dumps(old_cfg.to_dict(), ensure_ascii=False), encoding="utf-8"
    )

    store = ConfigStore()
    assert not (tmp_path / "SelectGo" / "config.json").exists()
    assert store.exists is True
    loaded = store.load()
    assert loaded.api_profiles[0].api_key == "sk-legacy-key"
    assert loaded.target_language == "日本語"

    # 保存后写入新目录，之后优先读取新配置
    loaded.target_language = "English"
    store.save(loaded)
    assert (tmp_path / "SelectGo" / "config.json").is_file()
    assert ConfigStore().load().target_language == "English"

    # 测试显式路径时不会回退读旧目录
    explicit = ConfigStore(tmp_path / "elsewhere" / "config.json")
    assert explicit.exists is False
    assert explicit.load().target_language == "简体中文"


def test_auto_update_default_and_roundtrip(tmp_path) -> None:
    cfg = default_config()
    assert cfg.auto_update is True
    cfg.auto_update = False
    store = ConfigStore(tmp_path / "auto_update.json")
    store.save(cfg)
    assert store.load().auto_update is False
    raw = json.loads((tmp_path / "auto_update.json").read_text(encoding="utf-8"))
    assert raw["auto_update"] is False
    raw.pop("auto_update")
    assert AppConfig.from_dict(raw).auto_update is True
    assert cfg.clone().auto_update is False
