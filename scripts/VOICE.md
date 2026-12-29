# 配音实现说明

本文说明当前仓库里视频旁白是如何生成、混音，以及发布时如何声明 AI 合成内容。配音只存在于本地二创脚本，Go MCP 服务本身不合成语音。

## 范围

视频旁白在 `scripts/remix_publish.py`。单独按文字生成 MP3 用 `scripts/text_to_mp3.py`。二创脚本当前仍只走御姐可控音色：

1. 从笔记文案起草或读取旁白文本
2. 用 Spark-TTS 生成御姐风中文语音
3. 用 ffmpeg 把旁白混进视频
4. 若发布，由 MCP 在创作者页勾选「笔记含AI合成内容」

图文笔记不会生成配音。只有目录里找到源视频时，才会走旁白流程。

## 总体流程

```text
content.txt / remix.json / --narration
        │
        ▼
   旁白文本 narration
        │
        ▼
 mlx_audio.tts.generate
 Spark-TTS-0.5B-bf16
 gender=female, pitch=0.5, speed=0.5, lang_code=zh
        │
        ▼
   yujie_*.wav  (16 kHz)
        │
        ├── ffmpeg → voice_yujie.mp3   （预览用）
        │
        ▼
 ffmpeg 混音 + 画面叠字
        │
        ▼
   video_theme.mp4  (H.264 + AAC)
```

入口函数是 `remix_note()`。有视频时依次执行：

- `generate_yujie_voice()` 生成 `voice_yujie.wav`
- ffmpeg 转成 `voice_yujie.mp3`
- `mix_video()` 叠画面文案并混音，写出 `video_theme.mp4`
- 删除中间文件 `voice_yujie.wav`、`video_overlay.png` 和编码日志

最终留给人工检查的是 `voice_yujie.mp3` 和 `video_theme.mp4`。

## 旁白文本

旁白字段是 `RemixPlan.narration`。来源优先级：

1. 命令行 `--narration`
2. 目录里已有的 `remix.json`
3. `draft_narration()` 自动草稿

自动草稿规则：

- 优先用正文，正文为空则用标题
- 按句号、问号、叹号切句，取前两句
- 若标题长度算法算出超过 36，则退回第一句，并截到 32

这套草稿只整理原文，不会看画面。要按画面重写旁白，需要改 `remix.json` 或传入 `--narration`。

`draft_plan()` 在旁白为空时会再次调用 `draft_narration()`，保证视频二创一定有可朗读文本。

## 运行环境

配音不走系统 Python。原因是系统环境通常没有 Pillow 和 mlx-audio。

| 项目 | 当前实现 |
| --- | --- |
| 解释器 | `python3.11`，`PATH` 中找不到时回退到 `~/.local/bin/python3.11` |
| 虚拟环境 | `~/.cache/xiaohongshu-remix/venv`，可用 `XHS_REMIX_HOME` 改根目录 |
| 推理框架 | Apple MLX，依赖本机 Metal GPU |
| TTS 库 | `mlx-audio==0.6.13` |
| 配套依赖 | `soxr`、`librosa`、`pillow` |
| 模型目录 | `~/.cache/xiaohongshu-remix/models/Spark-TTS-0.5B-bf16` |
| 模型仓库 | `mlx-community/Spark-TTS-0.5B-bf16` |
| 下载镜像 | `https://hf-mirror.com` |
| 混音工具 | 系统 `ffmpeg` / `ffprobe` |

首次准备：

```bash
python3 scripts/remix_publish.py --setup
```

`setup_runtime()` 会：

1. 用 python3.11 创建 venv
2. 安装固定版本 `mlx-audio==0.6.13` 以及 `soxr`、`librosa`、`pillow`
3. 若模型缺失，先尝试从 `/tmp/xhs_preview_003/models/Spark-TTS-0.5B-bf16` 复制
4. 仍缺失时，用 Hugging Face CLI `hf download` 拉取模型

日常二创时，`maybe_reexec_runtime()` 发现当前解释器没有 Pillow，就会 `exec` 到 remix venv 再跑同一脚本。配音命令本身也固定调用 venv 里的 `mlx_audio.tts.generate`，不依赖当前 shell 的 Python。

本机已安装版本（文档整理时）：

- Python 3.11.15
- mlx 0.33.0
- mlx-audio 0.6.13
- transformers 5.27.1
- librosa 0.11.0
- soxr 1.2.0
- ffmpeg 9.0.1
- 架构 arm64

## 用到的技术

### Spark-TTS

Spark-TTS 是中英双语的可控文本转语音模型。本仓库使用的是 mlx-community 转成 MLX 格式的 0.5B bf16 权重，底层语言模型是 Qwen2：

- `architectures`: `Qwen2ForCausalLM`
- `hidden_size`: 896
- `num_hidden_layers`: 24
- `num_attention_heads`: 14
- `vocab_size`: 166000
- `torch_dtype`: `bfloat16`
- 采样率：16 kHz

模型目录里有三块权重：

| 文件 | 作用 | 本机大小 |
| --- | --- | --- |
| `model.safetensors` | Qwen2 语言模型，负责根据文本和风格标签生成语音 token | 966 MB |
| `BiCodec/model.safetensors` | BiCodec 编解码器，把 token 还原成波形 | 597 MB |
| `wav2vec2-large-xlsr-53/model.safetensors` | 参考音频特征提取，主要用于声音克隆 | 1.2 GB |

当前脚本走的是 **可控 TTS**，不是声音克隆。调用时不传 `--ref_audio`，因此不会用 wav2vec2 去提取某段参考人声。音色由性别、音高、语速标签控制。

可控模式下，模型提示词形态为：

```text
<|task_controllable_tts|>
<|start_content|>旁白文本<|end_content|>
<|start_style_label|><|gender_0|><|pitch_label_1|><|speed_label_1|><|end_style_label|>
```

对应关系：

| 脚本参数 | 传入值 | Spark 内部档位 |
| --- | --- | --- |
| `--gender` | `female` | `gender_0` |
| `--pitch` | `0.5` | `low` / `pitch_label_1` |
| `--speed` | `0.5` | `low` / `speed_label_1` |

mlx-audio 里 Spark 只接受这些离散档位：`0.0`、`0.5`、`1.0`、`1.5`、`2.0`，分别映射到 `very_low`、`low`、`moderate`、`high`、`very_high`。脚本把音高和语速都固定成低档，再叠加女声，形成现在的「御姐」听感。

生成过程：

1. Qwen2 按提示词自回归生成 token
2. 遇到结束标记 `128258` 停止
3. 从输出中解析 `bicodec_semantic_*` 和 `bicodec_global_*`
4. BiCodec 用 global token 表示音色、semantic token 表示内容，解码成 16 kHz 波形

默认采样参数来自 mlx-audio 的 Spark 实现：`temperature=0.8`，`top_k=50`，`top_p=0.95`，`repetition_penalty=1.3`。脚本没有覆盖这些值。

模型卡许可证是 `cc-by-nc-sa-4.0`。

### mlx-audio

`mlx-audio` 是 Apple Silicon 上的 MLX 音频工具库。本项目只用它的 TTS 命令行：

```bash
~/.cache/xiaohongshu-remix/venv/bin/mlx_audio.tts.generate \
  --model ~/.cache/xiaohongshu-remix/models/Spark-TTS-0.5B-bf16 \
  --text "<旁白>" \
  --gender female \
  --pitch 0.5 \
  --speed 0.5 \
  --lang_code zh \
  --output_path <note_dir>/tts_raw \
  --file_prefix yujie
```

对应代码在 `generate_yujie_voice()`。实现细节：

- 每次先清空 `tts_raw/`，避免旧 wav 被误用
- 子进程环境默认 `HF_ENDPOINT=https://hf-mirror.com`
- 成功后取排序后的第一个 `yujie_*.wav` 复制为 `voice_yujie.wav`
- 失败时把 stdout / stderr 一并抛出

`--lang_code zh` 会传给 mlx-audio CLI。Spark 的 `generate()` 接收 `**kwargs`，但当前实现并不按 `lang_code` 切换前端或发音词典，中文主要靠模型本身和输入文本。

### ffmpeg 转码与混音

Spark 输出是 16 kHz wav。脚本先转一份 MP3 供试听：

```bash
ffmpeg -y -i voice_yujie.wav -codec:a libmp3lame -q:a 2 voice_yujie.mp3
```

成片混音在 `mix_video()`。先用 ffprobe 判断源视频有没有音轨，再分两条滤镜图。

源视频有原声时：

```text
[0:v][1:v]overlay=0:0:format=auto[v];
[0:a]volume=0.16[bg];
[2:a]aresample=44100,adelay=400|400,volume=2.2[vo];
[bg][vo]amix=inputs=2:duration=first:dropout_transition=0,alimiter=limit=0.95[a]
```

源视频没有原声时：

```text
[0:v][1:v]overlay=0:0:format=auto[v];
[2:a]aresample=44100,adelay=400|400,volume=2.2,alimiter=limit=0.95[a]
```

混音参数含义：

| 处理 | 参数 | 作用 |
| --- | --- | --- |
| 原声音量 | `0.16` | 把原声压成背景 |
| 旁白延迟 | `adelay=400\|400` | 左右声道都晚 400 ms 开口 |
| 旁白增益 | `volume=2.2` | 抬高 16 kHz 合成语音 |
| 重采样 | `aresample=44100` | 对齐常见成片采样率 |
| 混合时长 | `duration=first` | 以原视频音轨时长为准 |
| 限幅 | `alimiter=limit=0.95` | 防止旁白增益后削波 |
| 无原声 | `-shortest` | 成片时长取画面和旁白中较短的一边 |

画面处理与配音在同一次 ffmpeg 调用里完成：输入 0 是源视频，输入 1 是底部文案 PNG，输入 2 是旁白 wav。视频编码为 `libx264`、`preset medium`、`crf 20`、`yuv420p`；音频编码为 AAC 160 kbps，并加 `+faststart`。

脚本默认混的是源视频自带音轨。它没有单独的 BGM 输入参数。若源视频已经是替换过配乐的成片，混音时那条音轨会被当作背景声，音量降到 0.16。

## 关键代码位置

| 职责 | 位置 |
| --- | --- |
| 御姐参数常量 | `scripts/remix_publish.py` 中 `VOICE_GENDER` / `VOICE_PITCH` / `VOICE_SPEED` |
| 旁白草稿 | `draft_narration()` |
| 环境安装 | `setup_runtime()` |
| 调用 Spark-TTS | `generate_yujie_voice()` |
| 检查原声音轨 | `video_has_audio()` |
| 叠字与混音 | `mix_video()` |
| 串联二创 | `remix_note()` |
| 发布时带上 AI 声明 | `publish_note()` |
| 使用说明 | `scripts/README.md` |
| 文字转 MP3 | `scripts/text_to_mp3.py` |

Go 侧与配音的关系只有发布声明：

- REST / MCP 字段：`is_ai_generated`
- 页面操作：`xiaohongshu/publish.go` 的 `setAIDeclaration()`
- 选项文案：`笔记含AI合成内容`
- 声明失败会中止发布，避免漏标

二创脚本默认 `is_ai_generated=True`，因为成片带合成旁白。

## 产物与中间文件

有视频的笔记目录，二创后通常会留下：

| 文件 | 是否保留 | 说明 |
| --- | --- | --- |
| `remix.json` | 保留 | 含 `narration` 和 `is_ai_generated` |
| `voice_yujie.mp3` | 保留 | 旁白试听文件 |
| `video_theme.mp4` | 保留 | 叠字并混入旁白的成片 |
| `voice_yujie.wav` | 删除 | Spark 原始输出 |
| `tts_raw/` | 删除 | mlx-audio 输出目录 |
| `voice_encode.log` | 删除 | MP3 转码日志 |
| `video_encode.log` | 删除 | 成片编码日志 |

`is_generated_file()` 会把 `voice_*` 排除出源素材列表，避免把旁白文件当成待处理输入。

## 测试覆盖

`scripts/remix_publish_test.py` 明确不调用真实配音模型，也不调用发布接口。当前回归测试覆盖：

- 标题长度与截断
- `content.txt` 解析
- 旁白草稿字段存在
- `--narration` 覆盖
- 默认 `is_ai_generated=True`
- 画面叠字位置
- 发布账号校验

没有覆盖的部分：

- Spark-TTS 真实推理
- wav 是否生成、采样率是否为 16 kHz
- 混音后旁白是否可听、是否削波
- 无原声音轨视频的 `-shortest` 行为

要验证真实配音，需要本机 Metal 可用，并先执行 `--setup`。沙箱或无 GPU 环境里，`import mlx.core` 会报 `No Metal device available`。

## 当前限制

1. 二创脚本音色固定。单独转 MP3 可用 `scripts/text_to_mp3.py`：默认御姐音色，传入 `--ref-audio` 后按参考音频克隆。克隆时性别、音高、语速不生效。
2. 只处理视频。图文笔记不会生成 `voice_yujie.mp3`。
3. 旁白时长不跟画面对齐。文本过长时，有原声的成片仍按原视频时长截断；无原声时按较短一边结束。
4. 每次二创都会重新加载并调用 TTS 命令行，没有常驻推理进程。
5. 依赖 Apple Silicon + MLX。这套环境不能直接搬到没有 Metal 的机器。
6. Spark 的 pitch / speed 必须是离散档位，传入 `0.7` 这类中间值会在模型侧映射失败。
7. 自动旁白只根据原文截句，质量取决于 `content.txt` 或人工改写。

## 维护时怎么改

- 换旁白文案：改 `--narration` 或 `remix.json` 的 `narration`，再重新跑二创。
- 换听感：改 `VOICE_GENDER`、`VOICE_PITCH`、`VOICE_SPEED`。后两者只能用 Spark 支持的 `0.0 / 0.5 / 1.0 / 1.5 / 2.0`。
- 换模型：改 `SPARK_REPO` 和 `spark_model_dir()`，并确认新模型仍支持 `--gender/--pitch/--speed`。
- 调混音：改 `mix_video()` 里的原声音量、旁白延迟、旁白增益和限幅。
- 重建环境：删除或改 `XHS_REMIX_HOME` 后重新执行 `python3 scripts/remix_publish.py --setup`。
