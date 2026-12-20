# 第三方组件与服务

solosub 的 [AGPL-3.0-only 声明](NOTICE.md)仅覆盖项目有权许可的部分。第三方组件、模型和接口按各自条款使用。源码安装的 Python 依赖见 [requirements.txt](requirements.txt)。Windows 安装包使用单独的嵌入式运行环境，组件版本和许可副本应以实际构建产物为准。

## Windows 候选安装包

安装版采用本地 CPU 组件执行单稿、双稿和发音核对，随附上游分词代码的声明。完整模型由使用者主动下载或离线导入。源码安装可以另从上游取得 OneAsr CLI，该 CLI 内含日语分词数据。

Windows 安装包不分发 Visual C++ Runtime DLL。微软另行提供 [Visual C++ v14 Redistributable](https://learn.microsoft.com/zh-cn/cpp/windows/latest-supported-vc-redist?view=msvc-170)。用户仅在需要时按安装器提示获取。

Windows 媒体组件的实际版本、构建选项和替换方法见安装目录内的 licenses 说明及相同版本的 components.zip。PyAV 的 FFmpeg 8.1.1 动态库和独立 FFmpeg 9.0.2 命令行工具分别从源码编译。二者关闭 GPL、version3、nonfree 选项，使用 dav1d、Opus 和 zlib。命令行工具还包含未改动的 [LAME 3.100](https://lame.sourceforge.io/) 编码器，保留其 COPYING 和 LICENSE。录音使用标准 PortAudio。

## macOS 内测组件

macOS 包从 [python-build-standalone](https://github.com/astral-sh/python-build-standalone) 的 CPython 独立发行包和 Python 官方软件包索引安装运行依赖。macOS 上的 keyring 仅用于用户主动迁移旧会话。PyNaCl 继续加密项目会话，API 密钥使用本机文件权限保护。平台专用组件包括 PySide6 / shiboken6、keyring、PyNaCl、jaraco 组件以及 more-itertools。实际文件、版本及摘要见 [Mac 依赖锁定清单](tools/desktop-runtime.lock.json)。随包保留各 wheel 的发行元数据和许可、Python 许可及对轴上游的声明。临时签名使用系统 codesign 或构建机上的 [apple-codesign](https://github.com/indygreg/apple-platform-rs)，不代表 Apple 公证。用户自行在首次向导中获取模型，不随应用分发权重。

## 运行与打包

[PySocks 1.7.1](https://pypi.org/project/PySocks/1.7.1/) 采用 BSD-3-Clause，提供 Requests 的 SOCKS 代理支持。许可保留在 PySocks-1.7.1.dist-info/LICENSE。

| 组件 | 引入方式与许可 |
| --- | --- |
| [PySide6、Shiboken 和 Qt](https://doc.qt.io/qtforpython-6/licenses.html) | 使用未修改的动态库。按 LGPLv3 路径分发时，须保留适用声明和用户替换、重新链接及调试所需权利，并按许可提供相应源码。参见 [Qt 分发指引](https://www.qt.io/licensing/open-source-lgpl-obligations)。 |
| [FFmpeg](https://ffmpeg.org/legal.html)、[imageio-ffmpeg](https://github.com/imageio/imageio-ffmpeg)、[PyAV](https://github.com/PyAV-Org/PyAV) | 独立 FFmpeg 进程和 PyAV wheel 的动态库是两套构建。封装器使用 BSD 类许可，底层编解码库需按构建选项逐项核实。特别检查 [x264、x265](https://ffmpeg.org/general.html) 等组件、链接方式、源码及构建脚本。 |
| [OneAsr v2.1.3](https://github.com/eclipse005/OneAsr/tree/v2.1.3) | 独立命令行工具。配对对轴器另使用其原版 segmenter.rs，保留 [MIT 声明](https://github.com/eclipse005/OneAsr/blob/v2.1.3/LICENSE)。 |
| [ctc-forced-aligner-wgpu](https://github.com/eclipse005/ctc-forced-aligner-wgpu/tree/c126e6418c70507a3ddefbda32eb2d7ab157df22) | Apache-2.0，按固定提交下载构建。solosub 在临时构建目录加入 CPU 缓存、双稿对齐与发音打分。需保留原许可证、适用通知与修改记录。 |
| [jieba](https://github.com/fxsjy/jieba/tree/v0.42.1)、pypinyin、RapidFuzz、sounddevice、[PortAudio](https://www.portaudio.com/license.html) | MIT 类许可。PortAudio 的 ASIO 变体还涉及外部 SDK，应核对对应构建的授权。 |
| [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx)、[ONNX Runtime](https://github.com/microsoft/onnxruntime) | 分别为 Apache-2.0、MIT。另附 ONNX Runtime 上游的第三方通知。推理运行库与模型权重分开授权。 |
| 其他依赖 | Python 使用 PSF 许可。NumPy、PyAV、pycparser 使用 BSD 类许可。Requests 和 OpenCC Python 实现使用 Apache-2.0。certifi 包含采用 MPL-2.0 的证书集合。具体许可及原生依赖以实际随附文件为准。 |

中文分词使用结巴词典、词性表和常规分词代码。桌面包剔除了未启用的 Paddle 神经网络参数和供 Jython 使用的重复表。Windows 与 macOS 对齐组件的依赖声明见 [CPU-DEPENDENCIES.txt](third_party/licenses/CPU-DEPENDENCIES.txt)。

部分上游许可副本放在 [third_party/licenses](third_party/licenses/)。安装版还在 licenses 目录和 Python 包元数据内保留通知。仅提供项目主页或许可证链接不能自动代替二进制分发所需的相应源码。

## 模型

- [OmniASR CTC 300M v2 转换版](https://huggingface.co/aadel4/omniASR-CTC-300M-v2/tree/f2b3c39a62c061c27623c3f2d803294fbb954324) 由 aadel4 转换自 [Meta Omnilingual ASR](https://github.com/facebookresearch/omnilingual-asr)。固定版本和文件摘要见 [tools/models.json](tools/models.json)。
- [SenseVoice 量化版](https://huggingface.co/csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2025-09-09/tree/355f4d4884d8afd08aef04b9007a8556d7b463b2) 是可选项。转换作者 csukuangfj 标注的来源为 [ASLP-lab/WSYue-ASR](https://huggingface.co/ASLP-lab/WSYue-ASR/tree/main/sensevoice_small_yue)。基础模型 [SenseVoiceSmall](https://huggingface.co/FunAudioLLM/SenseVoiceSmall) 另列有 [FunASR 模型协议](https://github.com/modelscope/FunASR/blob/main/MODEL_LICENSE)。

软件包不附语音模型权重。使用方应按实际选择的模型版本核实授权、署名和再分发条件。转换仓库、上游模型和推理程序的许可证可能不同。

## 外部服务与宿主

豆包、千问、DeepSeek 及其他模型服务使用各自的账户和条款。可选的 Neon 集成调用用户安装的 Antigravity CLI。请核对 [Google 使用条款](https://antigravity.google/terms/)和 [CLI 使用边界](https://antigravity.google/docs/faq/)。Premiere Pro 和 Adobe 工具另行取得。本项目不提供第三方服务的账户、密钥或订阅。
