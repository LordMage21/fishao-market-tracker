# Test fixtures

`shop-new-7rows.png` is a raw in-game capture of the redesigned Fishmarket shop,
without the HUD overlay. It was provided with the 7-row shop update and is used
as a regression fixture for the real game font, row rhythm, colours and unit
price placement.

The tests resize this image at runtime for other resolutions; keep the original
PNG untouched so the pixel expectations stay stable.
