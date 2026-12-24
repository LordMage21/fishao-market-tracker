# Test fixtures

`shop-new-7rows.png` is a raw in-game capture of the 7-row Fishmarket shop
without the HUD overlay. It is the regression fixture for the real game font,
row rhythm, colours, unit-price placement, stack counts and the Rust HUD
pipeline (`hud_rs/tests/shop_tests.rs`, `hud_rs/tests/hud_stream_tests.rs`).

Keep the original PNG untouched; tests may resize or mask it at runtime.
