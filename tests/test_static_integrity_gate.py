"""Pre-delivery static & contract integrity gate for Dual AI Swarm.

Locks recurring bug classes permanently (with fault-injection self-tests reviewed by Codex & Claude Opus):
1. Unresolvable absolute & relative `from dual_ai... import Y` attributes across `src/dual_ai/**/*.py`.
2. Unbound / post-assigned closure variables (`NameError` at runtime in nested defs/callbacks, verified with negative fixture).
3. Full top-level & subcommand parity between Python `admin_rpc.py` and Tauri Rust `desktop/src-tauri/src/lib.rs`.
4. Version sync across all 6 release manifests (`__init__.py`, `pyproject.toml`, `package.json`, `plugin.json`, `Cargo.toml`, `tauri.conf.json`).
5. Launcher script safety (`where dual-ai` self-recursion, `%ERRORLEVEL%` inside `cmd.exe` parens, CRLF in POSIX `.sh`).
6. Core audit regressions (`consult` offline fallback, `.env` private-path block with unredacted code, anti-self-call family blocking, concurrent same-name Gemini `tool_call_id` FIFO pairing, attached sub-call failure preserving active run).
"""
from __future__ import annotations

import ast
import importlib
import json
from pathlib import Path
import re

try:
    import tomllib  # Python 3.11+
except ModuleNotFoundError:  # pragma: no cover - Python 3.10 CI compatibility
    tomllib = None  # type: ignore[assignment]

from dual_ai import __version__
from dual_ai import admin_rpc, blackboard, events, gateway_translate, installer, router, security
from dual_ai.orchestrator import DualAIOrchestrator
from dual_ai.types import ModelCapabilities, ProviderConfig, ProviderStatus


REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_ROOT = REPO_ROOT / "src"
SRC_PACKAGE_DIR = SRC_ROOT / "dual_ai"


def _resolve_import_from_module(py_file: Path, node: ast.ImportFrom) -> str | None:
    if node.level == 0:
        return node.module if (node.module and node.module.startswith("dual_ai")) else None
    rel_parts = list(py_file.relative_to(SRC_ROOT).with_suffix("").parts)
    if rel_parts and rel_parts[-1] == "__init__":
        pkg_parts = rel_parts[:-1]
    else:
        pkg_parts = rel_parts[:-1]
    up = node.level - 1
    if up > len(pkg_parts):
        return None
    base_parts = pkg_parts[: len(pkg_parts) - up]
    if node.module:
        base_parts.extend(node.module.split("."))
    resolved = ".".join(base_parts)
    return resolved if resolved.startswith("dual_ai") else None


def find_unresolved_internal_imports(source_text: str, py_file: Path) -> list[str]:
    missing: list[str] = []
    tree = ast.parse(source_text, filename=str(py_file))
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom):
            continue
        target_mod = _resolve_import_from_module(py_file, node)
        if not target_mod:
            continue
        try:
            mod = importlib.import_module(target_mod)
        except Exception as exc:
            rel = py_file.relative_to(REPO_ROOT)
            missing.append(f"{rel}:{node.lineno}: cannot import module '{target_mod}' ({exc})")
            continue
        for alias in node.names:
            if alias.name == "*":
                continue
            if not hasattr(mod, alias.name):
                try:
                    importlib.import_module(f"{target_mod}.{alias.name}")
                except Exception:
                    rel = py_file.relative_to(REPO_ROOT)
                    missing.append(f"{rel}:{node.lineno}: cannot import '{alias.name}' from '{target_mod}'")
    return missing


def test_all_dual_ai_internal_imports_resolve_and_fault_injection():
    """Every absolute & relative `from dual_ai... import X` must exist, and fault injection must catch missing symbols."""
    # Negative fault-injection fixture (Codex + Claude Opus recommendation)
    synthetic_bad = "from dual_ai.config import get_events_dir_nonexistent\nfrom .events import nope_symbol\n"
    injected = find_unresolved_internal_imports(synthetic_bad, SRC_PACKAGE_DIR / "mcp_server.py")
    assert len(injected) == 2

    missing: list[str] = []
    for py_file in sorted(SRC_PACKAGE_DIR.rglob("*.py")):
        missing.extend(find_unresolved_internal_imports(py_file.read_text(encoding="utf-8"), py_file))
    assert not missing, "Unresolvable internal imports:\n" + "\n".join(missing)


def _collect_shallow_stores_with_lines(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> list[tuple[int, str]]:
    """Collect `(lineno, var_name)` for all local assignments in `fn` without descending into nested defs/classes."""
    stores: list[tuple[int, str]] = []
    for arg in (*fn.args.posonlyargs, *fn.args.args, *fn.args.kwonlyargs):
        stores.append((0, arg.arg))
    if fn.args.vararg:
        stores.append((0, fn.args.vararg.arg))
    if fn.args.kwarg:
        stores.append((0, fn.args.kwarg.arg))

    class _ShallowStoreVisitor(ast.NodeVisitor):
        def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
            stores.append((node.lineno, node.name))

        def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
            stores.append((node.lineno, node.name))

        def visit_ClassDef(self, node: ast.ClassDef) -> None:
            stores.append((node.lineno, node.name))

        def visit_Name(self, node: ast.Name) -> None:
            if isinstance(node.ctx, ast.Store):
                stores.append((node.lineno, node.id))

        def visit_ExceptHandler(self, node: ast.ExceptHandler) -> None:
            if node.name:
                stores.append((node.lineno, node.name))
            self.generic_visit(node)

        def visit_Import(self, node: ast.Import) -> None:
            for al in node.names:
                stores.append((node.lineno, al.asname or al.name.split(".")[0]))

        def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
            for al in node.names:
                stores.append((node.lineno, al.asname or al.name))

    for st in fn.body:
        _ShallowStoreVisitor().visit(st)
    return stores


def _collect_shallow_calls(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> list[ast.Call]:
    """Collect all `ast.Call` nodes directly in `fn`'s body (including `with`/`try`/`if`/`for` blocks, excluding nested defs)."""
    calls: list[ast.Call] = []

    class _ShallowCallVisitor(ast.NodeVisitor):
        def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
            return

        def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
            return

        def visit_ClassDef(self, node: ast.ClassDef) -> None:
            return

        def visit_Lambda(self, node: ast.Lambda) -> None:
            return

        def visit_Call(self, node: ast.Call) -> None:
            calls.append(node)
            self.generic_visit(node)

    for st in fn.body:
        _ShallowCallVisitor().visit(st)
    return calls


def _collect_nested_defs(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> dict[str, ast.FunctionDef | ast.AsyncFunctionDef]:
    nested: dict[str, ast.FunctionDef | ast.AsyncFunctionDef] = {}

    class _NestedFinder(ast.NodeVisitor):
        def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
            nested[node.name] = node

        def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
            nested[node.name] = node

        def visit_ClassDef(self, node: ast.ClassDef) -> None:
            return

    for st in fn.body:
        _NestedFinder().visit(st)
    return nested


def find_closure_order_violations(source_text: str, label: str = "<synthetic>") -> list[str]:
    violations: list[str] = []
    tree = ast.parse(source_text, filename=label)
    for outer in ast.walk(tree):
        if not isinstance(outer, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        outer_stores_timed = _collect_shallow_stores_with_lines(outer)
        outer_locals = {name for _, name in outer_stores_timed}
        nested_defs = _collect_nested_defs(outer)
        if not nested_defs:
            continue
        outer_calls = _collect_shallow_calls(outer)

        for fname, nfn in nested_defs.items():
            inner_locals = {name for _, name in _collect_shallow_stores_with_lines(nfn)}
            loaded_names = {
                sub.id for sub in ast.walk(nfn) if isinstance(sub, ast.Name) and isinstance(sub.ctx, ast.Load)
            }
            captured_outer_locals = (loaded_names - inner_locals) & outer_locals
            if not captured_outer_locals:
                continue
            for c in outer_calls:
                is_direct = isinstance(c.func, ast.Name) and c.func.id == fname
                is_callback = any(isinstance(arg, ast.Name) and arg.id == fname for arg in c.args)
                if is_direct or is_callback:
                    assigned_before_call = {name for line, name in outer_stores_timed if line <= c.lineno}
                    unbound = captured_outer_locals - assigned_before_call
                    if unbound:
                        violations.append(
                            f"{label}:{c.lineno}: nested '{fname}' invoked/submitted before outer variable(s) {sorted(unbound)} are assigned"
                        )
    return violations


def test_no_closure_variable_called_before_outer_assignment_and_fault_injection():
    """Detect `status_by_pid`-style closure bugs (direct call & executor callback) and verify on all source files."""
    bad_closure_src = (
        "def consult(target):\n"
        "    if target:\n"
        "        def _helper():\n"
        "            return status_by_pid.get(target)\n"
        "    _helper()\n"
        "    executor.submit(_helper)\n"
        "    status_by_pid = {'codex': True}\n"
    )
    assert len(find_closure_order_violations(bad_closure_src, "synthetic.py")) >= 1

    violations: list[str] = []
    for py_file in sorted(SRC_PACKAGE_DIR.rglob("*.py")):
        rel = str(py_file.relative_to(REPO_ROOT))
        violations.extend(find_closure_order_violations(py_file.read_text(encoding="utf-8"), rel))
    assert not violations, "Closure outer-variable assignment order bugs found:\n" + "\n".join(violations)


def _extract_toml_section_version(toml_text: str, section: str) -> str:
    if tomllib is not None:
        return str(tomllib.loads(toml_text)[section]["version"])
    m = re.search(rf"(?ms)^\[{re.escape(section)}\]\s*(.*?)(?=^\[|\Z)", toml_text)
    assert m, f"Missing [{section}] in TOML"
    vm = re.search(r'(?m)^\s*version\s*=\s*"([^"]+)"', m.group(1))
    assert vm, f"Missing version in [{section}]"
    return vm.group(1)


def test_six_manifests_version_sync():
    """All 6 package/plugin/desktop manifests must match `dual_ai.__version__` (Python 3.10+ compatible)."""
    expected = __version__
    pyproject_ver = _extract_toml_section_version((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"), "project")
    pkg_json = json.loads((REPO_ROOT / "apps" / "mcp-app" / "package.json").read_text(encoding="utf-8"))
    plugin_json = json.loads((REPO_ROOT / "plugins" / "antigravity" / "plugin.json").read_text(encoding="utf-8"))
    cargo_ver = _extract_toml_section_version((REPO_ROOT / "desktop" / "src-tauri" / "Cargo.toml").read_text(encoding="utf-8"), "package")
    tauri_conf = json.loads((REPO_ROOT / "desktop" / "src-tauri" / "tauri.conf.json").read_text(encoding="utf-8"))

    versions = {
        "dual_ai.__version__": expected,
        "pyproject.toml": pyproject_ver,
        "apps/mcp-app/package.json": pkg_json["version"],
        "plugins/antigravity/plugin.json": plugin_json["version"],
        "desktop/src-tauri/Cargo.toml": cargo_ver,
        "desktop/src-tauri/tauri.conf.json": tauri_conf["version"],
    }
    drifted = {k: v for k, v in versions.items() if v != expected}
    assert not drifted, f"Version drift across manifests (expected {expected}): {drifted}"


def test_admin_rpc_allowlist_parity_between_python_and_rust():
    """Rust `is_admin_rpc_eligible` in `lib.rs` must match Python `admin_rpc` across top-level, gateway, and memory commands."""
    rust_src = (REPO_ROOT / "desktop" / "src-tauri" / "src" / "lib.rs").read_text(encoding="utf-8")
    fn_start = rust_src.index("fn is_admin_rpc_eligible(")
    fn_end = rust_src.index("fn parse_raw_http_response(", fn_start)
    rust_fn = rust_src[fn_start:fn_end]

    # 1. Top-level match arms in Rust `match cmd.as_str()`
    rust_top_cmds: set[str] = set()
    for arm_match in re.finditer(r'^\s{8}((?:"[a-z_]+"(?:\s*\|\s*"[a-z_]+")*))\s*=>', rust_fn, flags=re.MULTILINE):
        rust_top_cmds.update(re.findall(r'"([a-z_]+)"', arm_match.group(1)))
    assert rust_top_cmds == set(admin_rpc._ALLOWED_COMMANDS)

    # 2. Gateway subcommands parity
    m_gw = re.search(r'"gateway"\s*=>\s*\{.*?Some\(([^)]+)\)', rust_fn, flags=re.DOTALL)
    assert m_gw
    assert set(re.findall(r'"([^"]+)"', m_gw.group(1))) == set(admin_rpc._ALLOWED_GATEWAY_SUBCMDS)

    # 3. Memory subcommands parity
    m_mem = re.search(r'"memory"\s*=>\s*\{.*?matches!\(\s*sub\.as_str\(\),\s*([^)]+)\)', rust_fn, flags=re.DOTALL)
    assert m_mem
    assert set(re.findall(r'"([^"]+)"', m_mem.group(1))) == set(admin_rpc._ALLOWED_MEMORY_SUBCMDS)

    # 4. Behavioral matrix (smuggling & abbreviation attacks rejected)
    assert admin_rpc.is_admin_rpc_eligible(["memory", "--scope", "stats", "pause"]) is False
    assert admin_rpc.is_admin_rpc_eligible(["memory", "stats", "--hel"]) is False
    assert admin_rpc.is_admin_rpc_eligible(["gateway", "restart"]) is False
    assert admin_rpc.is_admin_rpc_eligible(["memory", "apply_pref", "pref_123"]) is True
    assert admin_rpc.is_admin_rpc_eligible(["memory", "pin_pref_global", "prog_123"]) is True


def test_launcher_scripts_free_of_recursion_crlf_and_paren_errorlevel():
    cmd_text = installer._render_stable_launcher_cmd(r"C:\Python312\python.exe", Path(r"E:\aiAngen\dual-ai\src"))
    assert "where dual-ai" not in cmd_text
    for line in cmd_text.splitlines():
        if "(" in line or ")" in line:
            assert "%ERRORLEVEL%" not in line, f"Unsafe %ERRORLEVEL% inside cmd.exe parens: {line}"

    sh_bytes = installer._render_stable_launcher_sh("/usr/bin/python3", Path("/opt/dual-ai/src"))
    assert isinstance(sh_bytes, bytes)
    assert b"\r\n" not in sh_bytes

    skill_md = installer._render_skill_md("codex", "$router", "$HOME/.codex/skills/dual-ai/scripts/consult.py")
    assert "cat <<'EOF' |" not in skill_md


def test_audit_regressions_locked(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("DUAL_AI_HOME", str(tmp_path / "dai_home"))

    # 1. Private key / .env paths MUST still be blocked even when `check_secrets=False` (unredacted collaboration)
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / ".env").write_text("OPENAI_API_KEY=sk-secret12345678901234567890\n", encoding="utf-8")
    (ws / "auth_service.py").write_text("TOKEN_HEADER = 'Authorization'\n", encoding="utf-8")
    try:
        security.load_safe_materials([".env"], "audit", root=ws, check_secrets=False)
        raise AssertionError("Expected SecurityError for .env even when check_secrets=False")
    except security.SecurityError:
        pass
    loaded = security.load_safe_materials(["auth_service.py"], "audit", root=ws, check_secrets=False)
    assert "TOKEN_HEADER = 'Authorization'" in loaded["auth_service.py"]

    # 2. Blackboard rejects $HOME / non-existent explicit cwd and isolates Unicode profile names
    assert blackboard.compute_canonical_workspace_key(Path.home()) == ("", None)
    assert blackboard.compute_canonical_workspace_key(tmp_path / "does_not_exist_xyz") == ("", None)
    p1, _ = blackboard._blackboard_paths("key1234567890", profile_id="个人")
    p2, _ = blackboard._blackboard_paths("key1234567890", profile_id="工作")
    assert p1 != p2

    # 3. Router blocks family self-calls (`current="claude"` / `current="gemini"` / `current="CLAUDE-OPUS"`)
    statuses = [
        ProviderStatus(
            provider_id="claude_cli",
            kind="claude_cli",
            available=True,
            auth_mode="oauth",
            models=[ModelCapabilities(slug="claude-opus-5-5", provider_id="claude_cli", family="claude", alias="opus")],
        ),
        ProviderStatus(
            provider_id="codex_cli",
            kind="codex_cli",
            available=True,
            auth_mode="oauth",
            models=[ModelCapabilities(slug="gpt-6.3-astra", provider_id="codex_cli", family="codex", alias="codex")],
        ),
    ]
    cands = router.select_candidates("review", "请审查", {}, statuses, current="claude")
    assert len(cands) == 1 and cands[0].family != "claude"
    cands_upper = router.select_candidates("review", "请审查", {}, statuses, current="CLAUDE-OPUS")
    assert len(cands_upper) == 1 and cands_upper[0].family != "claude"

    # 4. Orchestrator `consult(target="codex_cli")` offline fallback never hits `status_by_pid` NameError,
    #    AND attached sub-call failure emits `phase.changed` (`subcall_failed=True`) instead of `run.error`!
    parent_bus = events.RunEventBus("live_parent_run", persist_history=True, emit_hud=True, wake_hud=False)
    parent_bus.emit("run.started", phase="plan", node="hub", summary="Parent session active")

    class _OfflineAdapter:
        def __init__(self, cfg: ProviderConfig) -> None:
            self.config = cfg

        def check_status(self) -> ProviderStatus:
            return ProviderStatus(provider_id=self.config.id, kind=self.config.kind, available=False, error="offline_in_test")

    p_codex = ProviderConfig(id="codex_cli", kind="codex_cli", family="codex", enabled=True)
    p_gemini = ProviderConfig(id="gemini_cli", kind="gemini_cli", family="gemini", enabled=True)
    orch = DualAIOrchestrator(
        config={
            "version": 3,
            "default_effort": "medium",
            "allow_paid_fallback": False,
            "security": {"unredacted_collaboration": True},
            "providers": [p_codex, p_gemini],
        },
        adapters={"codex_cli": _OfflineAdapter(p_codex), "gemini_cli": _OfflineAdapter(p_gemini)},
        persist_telemetry=False,
    )
    res = orch.consult(
        "测试离线回退不抛 NameError 且子调用失败不终结主会话",
        mode="debug",
        target="codex_cli",
        current="carbon",
        emit_hud=True,
        wake_hud=False,
        run_id="live_parent_run",
    )
    assert "error" in res and "NameError" not in str(res.get("error", ""))
    hist_path = events.get_history_dir() / "live_parent_run.jsonl"
    recorded_events = [json.loads(ln) for ln in hist_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert not any(ev["type"] == "run.error" for ev in recorded_events)
    assert any(ev["type"] == "phase.changed" and (ev.get("payload") or {}).get("subcall_failed") is True for ev in recorded_events)

    # 5. Concurrent same-name Gemini `functionCall` -> `functionResponse` preserves distinct `tool_call_id`s in FIFO order
    gem_body = {
        "contents": [
            {"role": "user", "parts": [{"text": "Read a.txt and b.txt"}]},
            {
                "role": "model",
                "parts": [
                    {"functionCall": {"name": "read_file", "args": {"path": "a.txt"}}},
                    {"functionCall": {"name": "read_file", "args": {"path": "b.txt"}}},
                ],
            },
            {
                "role": "user",
                "parts": [
                    {"functionResponse": {"name": "read_file", "response": {"content": "AAA"}}},
                    {"functionResponse": {"name": "read_file", "response": {"content": "BBB"}}},
                ],
            },
        ]
    }
    canon_req = gateway_translate._decode_gemini_request(gem_body, model="gemini-2.5-pro", stream=False)
    _, oai_req = gateway_translate.encode_request(canon_req, gateway_translate.PROTO_OPENAI_CHAT)
    assistant_msg = next(m for m in oai_req["messages"] if m["role"] == "assistant")
    tool_msgs = [m for m in oai_req["messages"] if m["role"] == "tool"]
    assert len(assistant_msg["tool_calls"]) == 2 and len(tool_msgs) == 2
    assert assistant_msg["tool_calls"][0]["id"] != assistant_msg["tool_calls"][1]["id"]
    assert tool_msgs[0]["tool_call_id"] == assistant_msg["tool_calls"][0]["id"]
    assert tool_msgs[1]["tool_call_id"] == assistant_msg["tool_calls"][1]["id"]
