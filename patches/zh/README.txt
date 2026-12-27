汉化补丁备份（v1.05 数据源，2026-12-25 由 msc2 制作）

内容：
- installed.json               汉化补丁清单（40 个替换文件的路径与 SHA256）
- files/                       40 个被替换的游戏文件（汉化后的 bundle/catalog/metadata），
                               Steam 还原游戏后，这些是唯一的中文数据来源
- localization-patched.json    打过补丁状态下全部本地化表快照（"en"槽=中文，"de"槽=德文）

用途：
提取器（tools/extract.py）将在 v1.06 中支持三语数据提取，
中文数据将从本备份的 files/ 中读取（不再依赖游戏处于打补丁状态）。

注意：files/ 共 127.7MB，已加入 .gitignore，不会推送到公开仓库（汉化文本版权
归 B 站 @aaaewawea）。请勿删除本目录，三语功能依赖它。
