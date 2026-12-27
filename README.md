<p align="center">
  <img src="packaging/linux/deadsouls.png" width="160" alt="Dead Souls Recomp logo">
</p>

<h1 align="center">如龙 OF THE END PC 移植版 · 中文版<br>Yakuza: Dead Souls Recomp · Chinese edition</h1>

《如龙 OF THE END》（美版名 *Yakuza: Dead Souls*，PS3，日版 2011 年 · 美版 2012 年）重编译为原生 PC 程序，游戏时无需模拟器，游戏为 **中文**。英文请使用上游的原版。

*Yakuza: Dead Souls (Ryu ga Gotoku OF THE END, PS3, 2011 in Japan, 2012 in the US), recompiled into a native PC program, no emulator while
you play, in **Chinese**. For English, use upstream's original build.*

本项目是 [IvanBarbosaFilho/Yakuza-Dead-Souls-Recomp](https://github.com/IvanBarbosaFilho/Yakuza-Dead-Souls-Recomp)
的分支，在原项目基础上加入中文支持。原项目的完整说明（构建方法、技术细节等）见 [README_UPSTREAM.md](README_UPSTREAM.md)
或原项目页面。

*A fork of [IvanBarbosaFilho/Yakuza-Dead-Souls-Recomp](https://github.com/IvanBarbosaFilho/Yakuza-Dead-Souls-Recomp)
that adds Chinese. For the full documentation (building, how it works), see [README_UPSTREAM.md](README_UPSTREAM.md)
or the upstream page.*

> **本程序不含游戏本体。** 需要你自己的游戏光盘镜像。
>
> ***No game data is included.** You need your own copy of the game.*

## 中文版是怎样做的 · How the Chinese edition works

中文内容来自 **美希命** 为日版（BLJM60316）制作的汉化补丁。本移植版是用美版光盘重编译的，所以启动器会在安装时，用你的美版游戏和汉化补丁
在游戏旁边生成中文文件：剧情、字幕、图片取自汉化补丁，菜单等美版程序内的文字按美希命的译法翻译（美版独有的内容由本项目补译）。
标题画面、读取画面和开机画面使用日版的“龍が如く OF THE END”标志。游戏文件本身不会被修改。

*The Chinese comes from **美希命**'s translation patch for the Japanese release (BLJM60316). This port is
recompiled from the US disc, so at install the launcher builds the Chinese files beside the game from your US
game and the patch: story text, subtitles and art from the patch; the menus and other text inside the US program
translated in 美希命's terms (what only the US release has, translated by this project). The title, loading and
boot screens show the Japanese logo. Your game files are not changed.*

## 需要准备 · What you need

- 美版 PS3 光盘 **BLUS30826**（v1.00）的**解密**镜像（`.iso`）或解压后的文件夹（其他版本无法使用，详见 [README_UPSTREAM.md](README_UPSTREAM.md#which-copy-of-the-game)）<br>
  *The US PS3 disc **BLUS30826** (v1.00), as a **decrypted** `.iso` or its extracted folder (no other version works;
  see [README_UPSTREAM.md](README_UPSTREAM.md#which-copy-of-the-game)).*
- 中文：**美希命汉化补丁 v2**（日版 BLJM60316 的更新 PKG；v1 不适用），请到汉化作者的页面下载：https://www.bilibili.com/video/BV1Nu4T6eEWs/<br>
  *Chinese: **美希命's Chinese patch v2** (an update PKG for the Japanese BLJM60316), from the
  translator's page (link above).*
- Windows 10/11 64 位，支持 AVX2 的 CPU（Intel 四代 / AMD Ryzen 及以上），支持 Vulkan 的显卡，16 GB 内存，约 27 GB 硬盘空间<br>
  *Windows 10/11 64-bit, a CPU with AVX2 (Intel 4th gen / AMD Ryzen or newer), a Vulkan graphics card, 16 GB RAM,
  about 27 GB free disk space.*

## 安装 · Install

1. 从 [最新发布](../../releases/latest) 下载 `DeadSouls-Windows-Chinese.zip`，解压到本地硬盘的文件夹，例如 `D:\Games\DeadSouls`（不要放在 *Program Files*）。<br>
   *Download `DeadSouls-Windows-Chinese.zip` from the [latest release](../../releases/latest) and unpack it to a
   folder on a local drive (not Program Files).*
2. 运行 `Dead Souls Launcher.exe`，在“安装”页选择游戏（`.iso` 或文件夹），点“安装”。约需几分钟，安装后会逐一校验游戏文件。<br>
   *Start `Dead Souls Launcher.exe`, pick your game (`.iso` or folder) on the **Install** tab and press **Install**.
   It takes a few minutes and checks every game file afterwards.*
3. 在“主页 → 语言”选“中文”，选择汉化补丁（PKG），点“安装中文”。约需一两分钟，生成约 1.1 GB 的中文文件。<br>
   *On **Home → Language**, choose 中文, point to the translation patch (PKG) and press **Install Chinese**. It
   takes a minute or two and builds about 1.1 GB of Chinese files.*
4. 点“开始游戏”。<br>
   *Press **Play**.*

程序未经代码签名，Windows 首次运行可能会提示：点“更多信息 → 仍要运行”。

*The programs are not code-signed: if SmartScreen warns, choose More info → Run anyway.*

## DLC（可选）· DLC (optional)

美版的两个 DLC（追加服装、任务、道具等，可选一个或多个）可在“安装”页最下方的“DLC（可选）”安装：选择你自己的
DLC 安装包（`UP0177-BLUS30826_00-YAKUZADEADSOULS1.pkg` / `2.pkg`），点“安装 DLC”。不需要许可证文件（.rap）。
DLC 道具和夜店小姐的服装在神山的货车里找异仪田领取。日版里这些内容一部分要与已停止服务的手机游戏《如龙手机版》联动才能获得，
美版则作为 DLC 提供。

*The two US DLC packs (costumes, missions, items) install from **Install → DLC (optional)**: pick your own DLC
packages (`UP0177-BLUS30826_00-YAKUZADEADSOULS1.pkg` / `2.pkg`) and press **Install DLC**. No licence file (.rap)
is needed. Igita in Kamiyama's truck hands out the items and the hostess outfits. In Japan part of this content came
through a tie-in with the mobile game Ryu ga Gotoku Mobile, which has closed; the US release sold it as DLC.*

## 语言 · Language

本版只提供中文：生成中文文件后才能开始游戏。英文请使用 [上游的原版](https://github.com/IvanBarbosaFilho/Yakuza-Dead-Souls-Recomp)
（游戏会把数据复制到虚拟硬盘，中文版的这份副本是中文的，因此本版不再提供英文选项）。中文文件只需生成一次，放在游戏旁边，
不会修改游戏文件；重新安装游戏后需再生成一次。启动器界面的语言用右下角的“中文 / English”按钮切换。

*This edition is Chinese only: the game starts once the Chinese files are built. For English, use
[upstream's original build](https://github.com/IvanBarbosaFilho/Yakuza-Dead-Souls-Recomp) (the game copies its data
to its virtual HDD, and in this edition that copy is Chinese, so there is no English option). The Chinese files are
built once, beside the game, without changing the game's files; build them again after reinstalling the game. The
launcher's own language is the "中文 / English" button at the bottom right.*

## 更新 · Updates

启动器启动时会检查本项目的新版本，询问后再更新。游戏、存档、设置、按键、模组和中文文件都会保留。

*The launcher checks this fork for new releases at start and asks before updating. Your game, saves, settings,
controls, mods and Chinese files are kept.*

## 按键 · Keys

| 按键 Key | 功能 Action |
|---|---|
| **F1** | 帧数显示 · fps counter |
| **F2** | 移植版设置菜单 · the port's settings menu |
| **F3** | 对比 PS3 原版画面 · compare with the original PS3 look |
| **Alt+Enter** | 全屏 · fullscreen |

存档位置：程序文件夹内的 `work/gamedata/dev_hdd0/home/00000001/savedata`，与 PS3 / RPCS3 存档格式相同（美版 BLUS30826 存档），可直接复制。

*Saves are in `work/gamedata/dev_hdd0/home/00000001/savedata` in the port's folder, in the PS3's own format (US
BLUS30826 saves; RPCS3 saves can be copied in).*

## 已知问题 · Known issues

- 目前仅支持 Windows。<br>
  *Windows only for now.*
- 部分小游戏、教学目标、邮件等中文内容尚未在游戏中全部验证，如发现英文、乱码或错位，欢迎反馈。<br>
  *Some Chinese text (minigames, tutorial goals, mail) has not all been seen in play yet: please report any
  English, garbled or misplaced text.*
- **柏青哥（弹珠机）会卡死**：在柏青哥店选择“玩一会儿”后游戏会卡住，英文原版同样如此（上游移植的问题，已报告）。请不要选择游玩；
  如已卡住，关闭游戏并读取最近的存档。柏青哥店的支线任务本身可以正常完成。<br>
  *Pachinko freezes: choosing to play at the pachinko parlour freezes the game, in upstream's English build too
  (an upstream issue, reported). Don't choose to play; if it froze, close the game and load your last save. The
  parlour substory itself can be finished normally.*
- 卡拉OK 歌词：卡拉OK 小游戏的歌词与歌曲标题画面使用日版原版（日文；美版为罗马音和英文）。卡拉OK 过场动画中的歌词字幕为中文，
  采用后续作品官方中文版的歌词与歌名（个别字因字库缺字略作替换）；“指尖的去向”暂为我们的译名。<br>
  *Karaoke lyrics: the karaoke minigame shows the Japanese release's lyrics and song title cards (Japanese; the US
  release has romaji and English). The lyric subtitles in the karaoke cutscenes are in Chinese, using the official
  Chinese lyrics and song titles from later games (a few characters swapped for ones the font has); 指尖的去向 is still
  our own title.*

遇到问题请 [提交 issue](../../issues)，并附上日志 `work/logs/last_run_err.txt`（启动器“日志”页可查看）。

*Please [open an issue](../../issues) with the log `work/logs/last_run_err.txt` (shown on the launcher's Log tab).*

## 鸣谢 · Credits

- **中文汉化 · Chinese translation**（文本、字库、图片 · text, font and art）：**[乖僻老登美希命初见中](https://space.bilibili.com/1863789519)**
  （[汉化补丁页面 · patch page](https://www.bilibili.com/video/BV1Nu4T6eEWs/)）。经作者授权使用 · used with the
  translator's permission.
- **原移植项目 · The original port**：[IvanBarbosaFilho/Yakuza-Dead-Souls-Recomp](https://github.com/IvanBarbosaFilho/Yakuza-Dead-Souls-Recomp)
  及其贡献者 · and its contributors.
- **FlexBy**：60 FPS 补丁 · the 60 FPS patch.
- [ps3recomp](https://github.com/sp00nznet/ps3recomp)、[inFAMOUS 2 PC port](https://github.com/SamiEnazi/infamous2-port)
  及其他（完整名单见 [README_UPSTREAM.md](README_UPSTREAM.md#credits)）· and others (full list in README_UPSTREAM.md).
- 启动器中文字体 · The launcher's Chinese font：[Noto Serif SC](https://github.com/notofonts/noto-cjk)（SIL OFL 1.1）。

## 许可与声明 · License and legal

引擎代码采用 [MIT 许可](engine/LICENSE)，其余代码沿用原项目的条款；第三方库和字体的许可文件见 `launcher/assets/` 与 `packaging/licenses/`。
本项目为粉丝作品，供拥有正版游戏的玩家使用，与 SEGA 及索尼无关。仓库中不含任何游戏数据、固件或密钥，中文文件在安装时用你自己的游戏和汉化补丁生成，请勿分享游戏文件。
*Ryu ga Gotoku* / *Like a Dragon* / *Yakuza* 是 SEGA 的商标。

*The engine is under the [MIT License](engine/LICENSE); the rest of the code follows the upstream project's terms;
third-party libraries and fonts carry their own licenses (`launcher/assets/`, `packaging/licenses/`). A fan project
for people who own the game, not affiliated with or endorsed by SEGA or Sony. This repository contains no game
data, firmware or keys; the Chinese files are built at install from your own game and the translation patch. Do
not share the game's files. Ryu ga Gotoku / Like a Dragon / Yakuza is a trademark of SEGA.*
