# 笔记二创脚本

把下载目录里的图片、视频和 `content.txt` 做成可发布成片。视频旁白固定为御姐风：Spark-TTS 女声、低音、慢速。配音链路、模型和混音参数见 [VOICE.md](VOICE.md)。

默认只二创，不上传。发布前先看 `content_remix.txt`、主题图和 `video_theme.mp4`。

## 准备

本机需要 `ffmpeg`、`python3.11`。首次执行：

```bash
python3 scripts/remix_publish.py --setup
```

环境装在 `~/.cache/xiaohongshu-remix`，可用 `XHS_REMIX_HOME` 改位置。

## 二创

```bash
python3 scripts/remix_publish.py "/path/to/note_dir"
```

目录里放原始素材：`content.txt`、`01.jpg` 这类图片、可选 `video.mp4`。脚本会写出：

- `remix.json`：本次标题、正文、话题、画面文案、旁白
- `content_remix.txt`：发布用标题和正文
- `*_theme.jpg`：加了主题文案的图片，文案在画面上方
- `voice_yujie.mp3`、`video_theme.mp4`：御姐旁白和成片，视频文案在画面下方

自动草稿只根据原文整理，不会看图。若要按画面重写，先改 `remix.json` 或传入：

```bash
python3 scripts/remix_publish.py "/path/to/note_dir" \
  --title "白上衣配黑色包臀裙" \
  --content "白色修身短袖配黑色包臀裙，腰线收得很干净。" \
  --tags "穿搭,黑白穿搭,包臀裙,氛围感" \
  --overlay-title "温柔御姐感" \
  --overlay-subtitle "白上衣 × 黑包臀裙" \
  --narration "这套白上衣配黑裙，腰线收得很干净。站在木窗前面，温柔，也利落。"
```

## 发布

MCP 服务需已启动并登录。账号昵称必须与当前登录一致。

```bash
python3 scripts/remix_publish.py "/path/to/note_dir" \
  --publish --yes --account "你的账号昵称" --visibility "公开可见"
```

已有成片、只想上传时加 `--skip-remix`。

二创视频带御姐合成旁白，发布时默认勾选「笔记含AI合成内容」。

## 文字转 MP3

只生成音频，不上传。环境与二创脚本共用，需先 `--setup`。

默认御姐音色：

```bash
python3 scripts/text_to_mp3.py "今天天气一般，我在附近走了一圈。" -o speech.mp3
```

按参考音频克隆音色：

```bash
python3 scripts/text_to_mp3.py "要朗读的文字" \
  --ref-audio "/path/to/ref.m4a" \
  --ref-text "参考音频里实际说的话" \
  -o clone.mp3
```

参考音频请使用本人录音。脚本会去掉开头静音，并截取约 6 秒用于克隆。`--ref-text` 最好写成这 6 秒里实际说的话。克隆模式下性别、音高、语速参数不生效。

## 测试

```bash
python3 scripts/remix_publish_test.py
python3 scripts/text_to_mp3_test.py
```
