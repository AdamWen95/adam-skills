# adam-skills

[AdamWen95](https://github.com/AdamWen95) 的个人 Codex 技能仓库。可以按名称安装，也可以一次安装全部技能。更新时只同步从这里装过的技能。

## 技能清单

| 技能 | 适用场景 | 运行条件 |
| --- | --- | --- |
| [live-stage-mix · 歌手多舞台原声混剪](skills/live-stage-mix/SKILL.md) | 把同一首歌的多场演出按乐句剪成一次完整演唱，保留每场原声和对应画面，支持分屏合唱、歌词校时与烧录、水印自动选位、独立短版、转场精修、局部修订的音画核验及横竖版封面 | Python 3.11、随包依赖、FFmpeg 和 ffprobe，封面设计另需图片编辑工具，见[准备步骤](skills/live-stage-mix/references/workflow.md) |

## 快速安装

在 Windows 上使用 Git 和系统自带的 Windows PowerShell 5.1。以下命令也可以在 PowerShell 7 中运行。已有本地仓库时，直接进入仓库根目录即可。

```powershell
git clone https://github.com/AdamWen95/adam-skills.git
cd adam-skills
.\skills list
.\skills install live-stage-mix --preview
.\skills install live-stage-mix
```

`.\skills` 调用本仓库的 `skills.cmd`，无需修改 PATH 或系统执行策略。安装器只复制技能文件，目标是当前用户的 `~/.agents/skills/<技能名>/`。如果 Codex 尚未发现新技能，重新打开会话或重启 Codex。

### 做一支多舞台混剪

打开一个用于剪辑的工作目录，按[操作手册](skills/live-stage-mix/references/workflow.md)准备该目录里的 Python 环境。可以提供已有原片，也可以只给歌手和歌名。制作个人非商用混剪时，Codex 默认[直接搜索和下载公开可获取的素材](skills/live-stage-mix/references/sources.md#获取边界)，换歌、补场或换版本无需逐次确认。只想用本地文件时，在请求中说明即可。

```text
用 $live-stage-mix 把当前目录里同一首歌的三场录像混剪成一支 MP4。
从早期现场开场，副歌让不同年份的声音接力，最后一句和掌声留给同一场。
核对每遍的实际唱词，中文用繁体，保留英文。先试听换场，再导出带字幕的正片。
```

需要几个年份一起唱时，参阅[分屏合唱手册](skills/live-stage-mix/references/chorus.md)。准备主场现场混音和其他场单独提取的人声。支持 2–4 路分别取景、接缝羽化、先合唱后亮出分屏，并单独记录各声部和分屏的入出点。

> 用 $live-stage-mix 让近期现场先唱，早年现场回应，最后一遍副歌两场同唱。只留一套伴奏，先给我听两场人声和合唱。下一拍再分屏，早年在左、近期在右，中间柔和融合，最后回到近期现场收尾。

新项目的正式导出默认带白色半透明 `AdamWen` 水印，优先选右上角或左上角。请在导出前确认署名。其他作者可在 `edit/project.json` 中改 `watermark.text`，或设置 `"watermark": false` 关闭。参阅[水印设置](skills/live-stage-mix/references/workflow.md#成片水印)。

[歌词字幕](skills/live-stage-mix/references/workflow.md#现场歌词与字幕)按核实后的歌词表烧录，另存可编辑 SRT 和逐句检查图。脚本不会自动识别唱词。可以这样指定排版和署名。

> 用 $live-stage-mix 制作这两场演出的混剪，保留原片台标。歌词放在下方居中，两场同唱时只显示一行。把我的水印放在上方，避开台标和年份。

准备单独发布的[短版](skills/live-stage-mix/references/revisions.md#从定稿剪精华版)时，可指定副歌遍次、起句、入选场次和结尾。片名可放在开头或省略。

> 用 $live-stage-mix 另剪一支短版，从第二遍副歌的最后一句开始。每场唱完两小句再交接，保留末副歌的三场合唱和鞠躬。画面只保留年份、歌词和水印。

修改成片时，指出版本、时间点和需要保留的部分。只换画面时可[核对原声和保护区画面](skills/live-stage-mix/references/revisions.md#只改画面的核验)。

```text
用 $live-stage-mix 检查这支片 01:20 附近的换气。保留原版，
只改这个接点，末句和尾奏不要动。
```

遇到换场像空了一拍、鼓点抢拍或相邻现场调性不合时，可按[转场精修手册](skills/live-stage-mix/references/audio-transitions.md)定位并核验保护区。

> 用 $live-stage-mix 检查这支精华版中间那一场进出时的伴奏。保留画面、开头和结尾，听清原因再修声音，另存一版。

可以在混剪时一起制作封面，也可以单独给已有正片补做封面。参阅 [选帧、横竖版构图和导出](skills/live-stage-mix/references/covers.md)。图片设计需要可用的图片编辑工具，项目脚本负责抽帧、转码和尺寸检查，支持 16∶9、9∶16、4∶3 和 3∶4。

> 用 $live-stage-mix 给这支定稿做一套多舞台融合封面，用每场的实际镜头，横版 16:9、竖版 9:16 各一张，保留视频。

> 用 $live-stage-mix 沿用这张横版的字体和光色，只补一张 9:16 竖版，所有舞台都保留。

每首歌在工作目录内单独建项。成片在 `<歌曲目录>/output/`，时间线、试听和质检记录留在项目内。仓库不附带演出录像、歌词或成片。请使用有权剪辑的素材，公开发布前另行核实许可。

## 常用命令

| 命令 | 用途 |
| --- | --- |
| `.\skills help` | 查看参数和示例 |
| `.\skills list` | 列出本地仓库的正式技能 |
| `.\skills install <名称> [更多名称...]` | 安装指定技能，多个名称用空格分隔 |
| `.\skills install --all` | 安装当前所有正式技能 |
| `.\skills update --preview` | 用本地文件预览同步，不访问远端 |
| `.\skills update` | 从 GitHub 快进更新仓库，再同步已安装技能 |

安装命令也支持 `--preview`。重复安装相同版本会显示 `Skipped`。每个技能的 `.adam-install.json` 保存来源和文件摘要。手动添加、修改、删除文件，或遇到其他来源的同名目录时，安装器会停止并提示路径。请先把需要保留的目录完整备份，不要直接删除管理记录。

### 更新与恢复

保留仓库副本，使用跟踪 `origin/main` 的 `main` 分支。更新支持本仓库的 GitHub HTTPS 和 SSH 地址，需要干净的工作区、已发布的主分支和可快进的历史。首次发布前只能进行本地安装及测试。

- 更新会检查本地冲突，再获取远端版本，并用更新后的脚本同步。上游新增的技能需要主动安装，上游删除的技能保留本地副本。
- 每个技能独立替换。替换失败会尝试恢复该技能的上一版。若恢复也失败，保留并报告备份位置。多技能同步失败时应先检查已成功的项目。
- 仓库已快进但技能同步失败时，保留现场、解决占用或冲突后再运行 `.\skills update`。本地安装不需要访问 GitHub。

## 添加技能

1. 将 [模板](templates/skill-template/SKILL.md) 复制到 `skills/<名称>/SKILL.md`。目录名和 `name` 保持一致，用小写英文字母、数字和单个连字符，最长 63 字符。
2. 在 `description` 写明能力和触发场景。安装器读取顶层 `name` 和 `description`，推荐单行字符串。多行描述可用 `|` 或 `>` 引导的缩进块。
3. 将脚本、参考资料、元数据和依赖清单随技能一起存放。用相对路径引用，工作文件和虚拟环境放在安装目录外。同步更新上方清单。
4. 使用 `.\skills list` 和 `.\skills install <名称> --preview` 检查发现与安装，并在独立工作目录做一次真实任务验证。

## 开发验证

安装器测试在临时目录运行，模拟 Git 的获取和快进，不写入真实个人技能目录。运行测试无需安装 PowerShell 扩展模块。

```powershell
foreach ($shell in 'powershell.exe', 'pwsh.exe') {
    foreach ($test in 'Install', 'Update', 'Cli') {
        & $shell -NoProfile -ExecutionPolicy Bypass -File ".\tests\Test-$test.ps1"
        if ($LASTEXITCODE) { throw "$shell Test-$test failed" }
    }
}
```

另有[混剪离线测试](tests/test_live_stage_mix.py)。在已按操作手册安装依赖的 Python 3.11 环境中，从仓库根目录执行 `python .\tests\test_live_stage_mix.py -v`。测试以合成视频、测试音和图卡验证安装、对齐、试听、歌词烧录与导出、水印避让、成片导出、修订定位、分频读数、只改音频或画面的保护区检查、封面选帧与四种画幅的 JPG 导出。测试不调用图片生成服务，实际听感、口型和封面设计需另行审听和查看。

[分屏合唱测试](tests/test_chorus.py)使用隔离安装和合成信号，核对分屏显隐、跨帧率口型时间映射、融合带、单套伴奏、多声部电平、字幕、水印和异常输入。有 FFmpeg `rubberband` 时一并检查局部变速与移调。运行两组测试可用以下命令。

```powershell
python -m unittest discover -s tests -p 'test_*.py' -v
```
