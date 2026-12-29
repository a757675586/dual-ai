<#
.SYNOPSIS
    Dual AI Swarm automated pre-delivery verification gate.
    Exit codes: 0 = PASS, 1 = FAIL.
.PARAMETER Mode
    Quick (<60s: frontend test + 3-target build sync + static integrity & core regression tests)
    Full  (frontend test + 3-target build sync + full pytest suite + Rust lib unit tests)
#>
param(
    [ValidateSet("Quick", "Full")]
    [string]$Mode = "Full"
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
Push-Location $RepoRoot

function Invoke-Step {
    param([string]$Title, [scriptblock]$Action)
    Write-Host "==> $Title" -ForegroundColor Cyan
    & $Action
    if ($LASTEXITCODE -ne 0) {
        Write-Host "[FAIL] $Title (exit $LASTEXITCODE)" -ForegroundColor Red
        Pop-Location
        exit 1
    }
}

try {
    Invoke-Step "Frontend unit tests (apps/mcp-app)" {
        npm --prefix apps/mcp-app test
    }

    Invoke-Step "Single-source frontend 3-target build sync (MCP App + Web HUD + Tauri dist)" {
        npm --prefix apps/mcp-app run build
    }

    if ($Mode -eq "Quick") {
        Invoke-Step "Python static integrity, architecture guardrails & seamless continuity gate" {
            python -B -X utf8 -m pytest -q -p no:cacheprovider `
                tests/test_static_integrity_gate.py `
                tests/test_arch_guardrails.py `
                tests/test_seamless_continuity.py `
                tests/test_admin_rpc.py
        }

        Invoke-Step "Tauri Desktop Rust unit tests (cargo test --lib)" {
            cargo test --manifest-path desktop/src-tauri/Cargo.toml --lib -q
        }
    } else {
        Invoke-Step "Python full regression suite (pytest)" {
            python -B -X utf8 -m pytest -q -p no:cacheprovider
        }

        Invoke-Step "Tauri Desktop Rust unit tests (cargo test --lib)" {
            cargo test --manifest-path desktop/src-tauri/Cargo.toml --lib -q
        }
    }

    Write-Host "[PASS] Dual AI Swarm verification gate ($Mode) passed." -ForegroundColor Green
    Pop-Location
    exit 0
} catch {
    Write-Host "[FAIL] $($_.Exception.Message)" -ForegroundColor Red
    Pop-Location
    exit 1
}
