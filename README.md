# 运动视频高光剪辑工作流

这是一个面向网球、羽毛球等个人运动练习素材的半自动剪辑工作流。它不是追求一次性自动生成最终片，而是把机器擅长的“快速找候选片段”和人更擅长的“判断动作是否完整、是否值得保留”拆开处理。

## 设计思路

这个流程的核心是高召回和可追溯。

第一步先尽量多找可能是高光的片段，宁可多给一些可疑候选，也不要太早漏掉真正好的动作。候选会被切成短视频，并生成 contact sheet 和 manifest。manifest 记录每个候选来自哪个源视频、开始时间、结束时间和触发原因，这样人工反馈时可以精确说“这个片段往前补半秒”或“这个片段删掉后 1 秒”。

第二步进入人工复核。用户直接删除不想要的候选，或者对动作不完整的片段给出前后微调意见。这个阶段不删除原始素材，也不急着清理临时文件，因为所有判断都还可能被反复调整。

第三步才生成最终视频。最终成片只使用人工确认过的片段，按运动节奏重新排序，补上轻量转场、标题淡入淡出、封面缩略图和必要的画幅处理。确认最终版之后，再删除候选片段、旧 render、临时拼接文件等中间产物，只保留最终视频、封面和 final manifest。

## 剪辑思路

网球素材可以优先尝试声音锚点。击球声通常是短促、清脆、衰减很快的瞬态声音，适合作为精剪中心点。剪单个动作时，可以围绕击球声保留前后窗口，例如击球前 0.5 秒到击球后 1 秒，或者为了保留完整引拍和随挥，放宽到前 1.5 秒、后 2 秒。

脚步声和鞋底摩擦声不能简单当成击球声。它们往往更长、更拖尾，可能带有连续摩擦或尖锐滑动声。实际剪辑时应结合音频瞬态、频率特征和画面动作判断：如果峰值只对应脚步移动，没有球拍击球动作，就应标记为不确定或直接删掉。

羽毛球不默认复用网球的声音锚点。羽毛球击球声、场地环境声和动作节奏不同，需要单独验证可靠锚点。当前更稳妥的方式是先看视觉上的连续对打、身体移动和挥拍完整性，再逐步积累属于羽毛球自己的判断规则。

## 目录结构

```text
.
  configs/
    badminton_strict.yaml
    tennis_motion.yaml
  docs/
    workflow.md
  tools/
    highlight_selector/
      highlight_selector.py
  tests/
    test_selector_logic.py
```

## 使用方式

安装 Python 依赖：

```bash
python3 -m pip install -r requirements.txt
```

系统还需要安装 `ffmpeg` 和 `ffprobe`。

生成候选片段：

```bash
python3 tools/highlight_selector/highlight_selector.py path/to/video.mp4
```

网球或不想依赖声音时，可以使用偏视觉运动的配置：

```bash
python3 tools/highlight_selector/highlight_selector.py path/to/video.mp4 \
  --config configs/tennis_motion.yaml
```

候选输出默认在源视频同级的 `<视频名>_highlight_candidates/` 目录中，包含：

- `highlights.json`：候选片段的起止时间、得分和触发原因
- `preview.mp4`：快速预览视频
- `contact_sheets/`：每个候选的抽帧图

## 隐私约定

这个公开版不会包含个人素材、绝对路径、账号信息或本地运行目录。工具生成的 `highlights.json` 默认只记录输入视频的相对路径或文件名。实际剪辑项目中的 review clips、final videos、cover images 和 manifests 建议不要提交到公共仓库。
