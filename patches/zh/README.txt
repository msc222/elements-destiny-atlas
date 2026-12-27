汉化补丁备份（v1.05 数据源，2026-12-25 由 msc2 制作）

内容：
- installed.json               汉化补丁清单（40 个替换文件的路径与 SHA256）
- files/                       40 个被替换的游戏文件（已于 2026-12-27 删除；
                               中文文本已完整快照至 localization-patched.json，游戏目录
                               当前就处于打补丁状态，中文数据直接可读）
- localization-patched.json    打过补丁状态下全部本地化表快照（"en"槽=中文，"de"槽=德文）

用途：
extract.py（v1.06 起）的三语提取：
- 中文（zh）：当前游戏文件里汉化后的 en 表（即本目录快照的同一数据源）
- 英文（en）：.elements-destiny-zh\backup\ 里被替换前的原版 en 表
- 德文（de）：原版 de 表（汉化未改动）

注意：localization-patched.json 已入库；汉化文本版权归 B 站 @aaaewawea。
如游戏目录里的 .elements-destiny-zh\backup\ 被删除，英文数据源就没了，请勿删除。
