# 新歌操作手册

先进入用于保存歌曲的工作目录，以下命令在同一个 PowerShell 会话中运行。`$skill` 指向包含本技能 `SKILL.md` 的目录，`$id` 是工作目录下的新文件夹名。下面用虚构的《夜航》说明用法，入出点仅用于解释格式。

## 1　运行环境

需要 Python 3.11、可调用的 FFmpeg 和 ffprobe。建议使用含 libass、libx264、AAC、loudnorm 和 alimiter 的 FFmpeg 9.x。编码时会试跑 NVENC，不能用时改用 libx264。中文排版使用 Noto Serif SC 和 Microsoft JhengHei，缺少时检查字体回退和实际字形。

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

导入后的空白段落只作索引。将 sources.csv 里的公开出处同步到对应场次的 url 字段，时间表才能带出链接。完整的歌名与输出用文件名分开保存。根据原片帧率选 24、25、30、50 或 60，默认 25。导入后在 `sources.csv` 补充原页、演期依据、许可范围、真实质量与取舍，不把这些手填字段当下载授权。歌词若需补充，等时间线稳定后再编辑。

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
- 当前通用引擎支持 2–36 段，每段至少 5 秒，单场可多次回切。若新歌的上下句不在同一处停顿，先重排，不要为凑切点数切掉半个字。
- `fade` 是音频等功率交叉的完整秒数，0–1。无标记时默认 9 毫秒淡出入。`instrumental: true` 仅用于确认交叠范围不会出现双人声的间奏。试听后可用 `auditioned` 指定 `dip` 或 `overlap`，后者需要正长度与足量前后余量。
- `video_fade_frames` 为硬切 0 或不超过两秒的偶数帧。画面与声音各保留半个过渡的两侧余量，例如 25 fps 下 8 帧叠化需在两边各留 4 帧。画面叠化不缩短乐句。
- 单场整体微调 `match_gain_db` 为 ±3 dB 以内。首次标注可用 `label_delay`、`show_label`，重复段在歌词模式下会识别标签开头的四位年份并短暂显示。按需调整 `title_start`、`title_end` 避开原片署名。标题、艺名、字幕样式的默认值参考 [画面脚本](../scripts/picture.py)。
- 需要歌词时在配置顶层加 `"lyric_file": "lyrics.csv"`，文件放在 `edit/`。不需要时删除该字段。UTF-8 CSV 以成片秒数计，起止递增、不重叠、不能超过总长。以下为虚构文案，不能拿来代替实际歌词。

```csv
in_s,out_s,text
12.40,16.08,第一盞燈照亮歸途
16.28,20.48,遠處的船慢慢靠岸
```

## 4　试听、导出与验收

```powershell
& $py $mix check $id
& $py $mix listen $id --cut 1 --side 18
& $py $mix finish $id
```

`check` 验证媒体、帧余量和歌词时间，写 `analysis/draft.csv`。`listen` 以 1 为首个接点，每侧最多取指定秒数，受相邻段长限制，在 `tests/批次/` 写同一基准电平的 WAV。需要试听叠化时先把 `fade` 设置为 0.01–1 秒。试听 WAV 不带母带限幅，只用于判断衔接。检查听感后写回入出点、方法、歌词与转场说明。

`finish` 从原片渲染，按完整场次匹配电平并控制成片响度，检查 AAC 和画面后将单个 MP4 放入 `output/`。日志在 `logs/`，字幕、正式时间表、质量数据、同步抽查和 SHA-256 在 `analysis/`。没有歌词时跳过字幕项，其余检查照做。失败时读报错、检查原片与参数，重做受影响的步骤，不能把失败当成功。

若用户明确要检查片或另附字幕，可在通过 `check` 后使用 [批次工具](../scripts/mix.py) 的 `build` 模式。它会另做两种试接、换场片和可选 SRT，指定的 `trial_cut` 为相邻合计至少 30 秒的接点。将实际输出的批次目录传给 [逐帧抽检](../scripts/audit_relay.py)。已有 `edit/local.json`、`join_plan`、`master_file` 或定制接点的工程走其自身维护入口，避免通用流程丢失微调。

```powershell
& $py (Join-Path $skill 'scripts\mix.py') $id build
# $batch 指上一步生成的本歌 output 下的批次目录
& $py (Join-Path $skill 'scripts\audit_relay.py') $id $batch
```
