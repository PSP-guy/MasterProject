# Third-Party Notices

本项目包含或依赖以下第三方组件。各组件的版权与许可归其各自作者所有；完整许可证文本随对应组件/Release 一并提供。

## Runtime

| 组件 | 用途 | 许可 |
|---|---|---|
| Python 3.12（便携运行时） | 本地服务端与工具运行时 | Python Software Foundation License 2.0 |
| pycryptodome | 协议 AES 加密/解密 | BSD-2-Clause |
| Pillow | 图像处理（完整回归、可选工具） | MIT-CMU |
| numpy | 数值处理（完整回归、可选工具） | BSD-3-Clause |
| cryptography | 无 openssl 时生成本地自签 HTTPS 证书 | Apache-2.0 / BSD-3-Clause |
| cffi | cryptography 的 C 绑定依赖 | MIT |
| pycparser | cffi 的 C 解析依赖 | BSD-3-Clause |

## 客户端注入与补丁

| 组件 | 用途 | 许可 |
|---|---|---|
| BepInEx 5.4.23.3 | Unity Mono 插件加载 | LGPL-2.1 |
| UnityDoorstop 4.4.0 | BepInEx 注入器（`winhttp.dll`、`doorstop_config.ini`） | LGPL-2.1 |
| HarmonyX / MonoMod / Mono.Cecil（随 BepInEx/构建依赖） | 运行时方法补丁/IL 构建 | MIT / LGPL-2.1（以各组件分发文件为准） |
| dnlib | IL 补丁脚本的元数据读写库 | MIT |

## 说明

- BepInEx / UnityDoorstop 的许可证、版权与来源说明随 `client/bepinex-base/` 中的组件文件一同保留。
- `runtime/python/` 中保留了便携 Python 的第三方许可与元数据文件；Pillow/numpy/cryptography/cffi/pycparser 的许可证文本随包元数据保留。
- 本项目不包含任何官方游戏客户端、官方 `Assembly-CSharp.dll`、`BrownDust II.exe`、官方音画资源或 AI 模型权重。
- 本项目自身原创与修改部分采用 PolyForm Noncommercial License 1.0.0；完整条款见 [LICENSE](LICENSE)。
