# 新歌操作手册

先进入用于保存歌曲的工作目录，以下命令在同一个 PowerShell 会话中运行。`$skill` 指向包含本技能 `SKILL.md` 的目录，`$id` 是工作目录下的新文件夹名。下面用虚构的《夜航》说明用法，入出点仅用于解释格式。

## 1　运行环境

需要 Python 3.11、可调用的 FFmpeg 和 ffprobe。建议使用含 libass、libx264、AAC、loudnorm 和 alimiter 的 FFmpeg 9.x。编码时会试跑 NVENC，不能用时改用 libx264。中文排版使用 Noto Serif SC 和 Microsoft JhengHei，英文歌词使用 Georgia。默认水印使用 Segoe UI Semibold。开启水印时，Pillow 需要能加载 `seguisb.ttf`、`NotoSerifSC-VF.ttf`、`msjh.ttc`，排有歌词时还需要 `georgia.ttf`。字体不随包分发。

下例按本仓库的默认安装位置设置变量。项目内技能或直接试用源码时，把 `$skill` 改为实际技能目录。优先使用已有、依赖匹配的项目环境。首次准备可按 [版本锁](../requirements.lock) 创建独立环境，避免修改已有环境。

```powershell
$skill = Join-Path $HOME '.agents\skills\live-stage-mix'
$mix = Join-Path $skill 'scripts\live_mix.py'
$py = '.\.venv\Scripts\python.exe'
Get-Command ffmpeg,ffprobe
if (Test-Path -LiteralPath '.\.venv') { throw '请先检查已有环境，仅在新工作区执行此安装示例' }
py -3.11 -m venv .venv
& $py -m pip install -r (Join-Path $skill 'requirements.lock')
& $py -m pip check
& $py $mix --help
```

已有环境可直接设置前三个变量并运行最后两条检查命令。也可用 `uv pip install --python $py -r (Join-Path $skill 'requirements.lock')` 安装同一份锁。版本锁包含可选的 yt-dlp 和 yt-dlp-ejs。仅在素材获取确有需要时才调用它们。安装依赖前检查联网条件，各步失败先排查。处理本地媒体可复用 [core.py](../scripts/core.py) 中有超时的 `media`，不要把凭据或带签名链接传给记录参数的日志函数。

## 2　每首歌独立建项

```powershell
$id = 'night-flight-live'
& $py $mix new $id --artist '示例歌手' --song '夜航' --fps 25
```

先建目录，再按 [选片与获取](sources.md) 工作。未导入任何素材时，`edit/project.json` 的 `stages` 为空。将候选资料存在本歌的 `research/`，选定的本地单曲放在 `sources/`。文件名含空格时保持引号。用完整场次证据确定是否显示年份，未知年份直接省略。

```powershell
& $py $mix import $id --take '早期音樂會' "$id\sources\early.mkv" --take '巡演終場' "$id\sources\late.mp4"
& $py $mix analyze $id
& $py $mix locate $id 15.32 62.56 112.84
```

本地已有文件也可在 `new` 后直接追加多组 `--take '显示名' '路径'`，跳过 `import`。首次导入一次列出所有独立场次。项目外文件会被复制，本歌 sources 下已有的文件原地使用。每个来源均须带声音和动态画面。当前入口支持 2–12 个独立现场，每份 5–660 秒。对长录像先定位并保留单曲前后余量，对 HDR 或隔行素材先制备逐行 SDR 副本。不要为了满足工具时长限制截掉歌词。

导入后的空白段落只作索引。将 sources.csv 里的公开出处同步到对应场次的 url 字段，时间表才能带出链接。完整的歌名与输出用文件名分开保存。根据原片帧率选 24、25、30、50 或 60，默认 25。导入后在 `sources.csv` 补充原页、演期依据、真实质量与取舍。`permission` 按[选片与获取](sources.md#获取边界)记录，未知可留空。歌词若需补充，等时间线稳定后再编辑。

## 3　把索引整理成一遍完整演唱

1. **先选参考**。导入生成的 `stages` 各含一份完整原片，只供分析。在运行 `analyze` 前把 `reference` 设为结构最完整的原片 ID。该命令写入 `analysis/media.csv`、`music.json`、各场的 `*-music.csv`、非参考场的 `*-dtw.csv` 和原片指纹。
2. **逐句落点**。标记参考版每句起音、尾音、呼吸、节拍和重复次数。`locate` 读入参考原片的秒数，在 `analysis/phrase-map.csv` 给出其他现场的映射中位数和跨度。跨度大、数句挤在一个点、重复副歌、即兴与停顿要听原片。算法只能提候选，必须再看嘴型、听字头、查鼓点。更换原片或参考场次后重做分析。
3. **实际剪辑**。按成片顺序重排 `edit/project.json` 的 `stages`。重复出场复制同一场的记录，沿用 ID、文件、标签、URL 和整场增益，单独填写该段入出点。保留索引 ID 对应的场次。未采用的来源仍在来源表中，无需硬塞进时间线。禁止把每场原片整首顺次连接。

单段示例如下。淡出参数写在离场的一段，最后一段的两种过渡量均设为零。

```json
{
  "id": "stage01",
  "label": "早期音樂會",
  "file": "early.mkv",
  "section": "第一段主歌",
  "start": 12.04,
  "end": 34.76,
  "fade": 0.18,
  "video_fade_frames": 8,
  "instrumental": true,
  "transition": "钢琴尾音延续到下一场，抬头时切近景"
}
```

- `start` 和 `end` 是该文件自身时间轴的秒数，出点不含末帧。长录像截出的短片从本地容器零点重新计时。工程按帧舍入，起止时间戳有差别时必须保持音画共用时间原点。
- 普通接力支持 2–36 段，每段至少 5 秒，单场可多次回切。若新歌的上下句不在同一处停顿，先重排，不要为凑切点数切掉半个字。
- `fade` 是音频等功率交叉的完整秒数，0–1。无标记时默认 9 毫秒淡出入。`instrumental: true` 仅用于确认交叠范围不会出现双人声的间奏。试听后可用 `auditioned` 指定 `dip` 或 `overlap`，后者需要正长度与足量前后余量。
- `video_fade_frames` 为硬切 0 或不超过两秒的偶数帧。画面与声音各保留半个过渡的两侧余量，例如 25 fps 下 8 帧叠化需在两边各留 4 帧。画面叠化不缩短乐句。
- 单场整体微调 `match_gain_db` 为 ±3 dB 以内。首次标注可用 `label_delay`、`show_label`，重复段在歌词模式下会识别标签开头的四位年份并短暂显示。按需调整 `title_start`、`title_end` 避开原片署名。标题、艺名、字幕样式的默认值参考 [画面脚本](../scripts/picture.py)。

### 分屏合唱

两场或更多现场同唱时，先按[合唱选段、声部与分屏](chorus.md)准备独立人声，在配置顶层写 `choruses`。主时间线仍按独唱顺序填写，只有合唱的客场从导入表引用，不能把同一句作为新段再接一遍。可以只留一段主场。用 `listen $id --chorus` 试听，再用 `finish` 同步导出。批次工具 `mix.py build` 不处理合唱。

### 现场歌词与字幕

1. 新剪正片默认带歌词。优先听获准使用的现场原声，逐句对照内嵌歌词、授权文本或用户给的词。确认口语、改词、漏唱和临时换语种，中文转写为繁体，英文保留英文。唱词已清楚且正确时可保留原字幕。遇到原片残留上一句、双行滚动字或两路各带字幕，优先找同场干净画面，再考虑不伤人物和原署名的重构。不要叠两套字。
2. 声音定稿后按**成片时间**写 `edit/lyrics.csv`，并在配置顶层设 `"lyric_file": "lyrics.csv"`。由剪辑者完成听写与校时，命令本身不会识词或转繁体。无可靠依据时标明缺口，整片不要歌词时省略 `lyric_file`。不要为凑数写猜测或空表。
3. 每个乐句一行，先标首字、换气和真正收音。起显可先试在字头前约 0.1 秒，按发音修正。对唱与轮唱按当句实际歌手走，合唱同句共用一行。重复副歌分别听，不能复制固定间隔。英文尾音紧接中文时拆听交界两侧，尤其检查中文首字。长句按语义换行，长音留到收束，纯停顿、尾奏与掌声不挂旧词。换顺序、剪短或变速后重算受影响时码。
4. 新项目默认 `"lyric_style": "clean"`。横版 1080p 的中文用 Noto Serif SC，英文用 Georgia，字形中心在 (960, 958) 附近，暖白、薄暗描边和柔影，不铺底条。普通句约 115 毫秒淡入、105 毫秒淡出，末句稍长。确需遮挡原有底部字幕时，可试 `"lyric_style": "shaded"`，检查是否遮到原片标识。旧配置未指定样式时延续原排版。定制画幅按实际画布缩放，分屏在两路合成完后统一上字。个别近景压到嘴或话筒时优先微调安全取景或字幕位置，避免字幕随人跳动。
5. 运行 `check` 后用 `finish` 烧录。逐句查看 `analysis/lyrics-preview-*.jpg` 中的实拍字形，再听首尾与转换点，确认没有缺字、截断、叠字和提前换词。中点像素检查无法证明唱词正确。保留可编辑表和 `analysis/lyrics.srt`，用户需要独立字幕时再交付 SRT。已有专用脚本的项目同步校对它的实际字幕入口。

下表使用虚构示例。UTF-8 CSV 的起止单位为成片秒数，按时间递增，不重叠且不超过总长。

```csv
in_s,out_s,text
12.40,16.08,第一盞燈照亮歸途
16.28,20.48,遠處的船慢慢靠岸
```

### 成片水印

用 `live_mix.py new` 建项时会在 `edit/project.json` 顶层写入以下默认配置。新剪的横版和竖版分别按最终构图选位。已有配置没有 `watermark` 时保留原行为，需补加时写入此项。明确关闭用 `"watermark": false`。

```json
{
  "watermark": {"text": "AdamWen", "opacity": 0.35, "position": "auto"}
}
```

- 正片只加一次，保留片源已有台标和署名。先检查右上、左上。两边都有内容时向上侧中间移动，再沿四边或中部找空位。优先让文字与其他文字分开。主体短暂经过可以接受，避免水印追着人移动。全片一个位置确实不合适时，定制渲染可在换场处换位。
- `finish` 在硬切和叠化两条路径都会抽查各段明暗和纹理，叠加后只编码一次。字号按 1920×1080 下 Segoe UI Semibold 54 像素设置，白色字形约 254×41，贴右上时距右 76、距顶 56 像素。水印随正片淡入淡出。选择和估计值在 `analysis/quality.json` 的 `watermark`，各段实拍样帧在 `analysis/watermark-preview.jpg`。
- 自动评分只能发现疑似干扰。查看样帧并抽查出现徽标、歌词、强灯、分屏和换场的时刻。已知占位可用 `"avoid": [[1500, 0, 420, 160]]` 标出，单位是成片像素，依次为左、上、宽、高。也可用 `position` 固定位置，常用值有 `top-right`、`top-left`、`top-center`、`left`、`right`、`bottom-right`、`bottom-left` 和 `bottom-center`。避开歌词、年份和片名，复核完整字形。发现冲突时保留旧版，用新批次调整。
- 专用渲染脚本可调用 [watermark.py](../scripts/watermark.py) 的 `plan(配置, (宽, 高), 灰度样帧, reserved=占位矩形列表)`，样帧取最终画幅的缩小图。将返回的 RGBA 图层 `layer` 在 `xy` 处合成到成片画布，再统一淡黑。已有署名层时直接调整该层。只有带字成片时，不用另一层文字覆盖旧字，先查无字母版或原工程。单改水印后比对音频包或解码样本、歌词时码和画面保护区。

## 4　试听、导出与验收

```powershell
& $py $mix check $id
& $py $mix listen $id --cut 1 --side 18
& $py $mix finish $id
```

`check` 验证媒体、帧余量和歌词时间，写 `analysis/draft.csv`。`listen --cut` 只比较主场换场，以 1 为首个接点，每侧最多取指定秒数，受相邻段长限制，在 `tests/批次/` 写同一基准电平的 WAV。需要试听叠化时先把 `fade` 设置为 0.01–1 秒。试听 WAV 不带母带限幅，只用于判断衔接。检查听感后写回入出点、方法、歌词与转场说明。

`finish` 从原片渲染，按完整场次匹配电平并控制成片响度，检查 AAC 和画面后将单个 MP4 放入 `output/`。日志在 `logs/`，字幕、正式时间表、质量数据、同步抽查和 SHA-256 在 `analysis/`。未配置歌词时跳过字幕项，其余检查照做。新项目记得按上文明确设置 `lyric_file`。失败时读报错、检查原片与参数，重做受影响的步骤，不能把失败当成功。

只需要独立字幕时，直接取 `analysis/lyrics.srt`。需要检查片时，可在通过 `check` 后用[批次工具](../scripts/mix.py) 的 `build` 模式。批次工具不自动添加水印，正式带水印版本请用 `finish` 或已接入水印的专用入口。它会另做两种试接、换场片和可选 SRT，指定的 `trial_cut` 为相邻合计至少 30 秒的接点。将实际输出的批次目录传给 [逐帧抽检](../scripts/audit_relay.py)。已有 `edit/local.json`、`join_plan`、`master_file` 或定制接点的工程走其自身维护入口，避免通用流程丢失微调。

```powershell
& $py (Join-Path $skill 'scripts\mix.py') $id build
# $batch 指上一步生成的本歌 output 下的批次目录
& $py (Join-Path $skill 'scripts\audit_relay.py') $id $batch
```
