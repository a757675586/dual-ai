// Prevents an extra console window on Windows in release builds!
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

fn main() {
    if dual_ai_swarm_lib::try_run_update_handoff() {
        return;
    }
    dual_ai_swarm_lib::run()
}
