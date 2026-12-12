# WheelBudget

　　**AI 项目装在 D 盘，为什么 C 盘会先满？** 安装依赖时，压缩包可能先在系统盘的缓存里展开。WheelBudget 在下载大包前读取锁文件，按磁盘列出安装占用，还能算出把缓存放到安装盘是否有用。

　　[English](README.md) · [本地交互示例](docs/index.html) · [实测记录](docs/measurements.md)

## 先试一次

　　下载仓库后双击 **docs/index.html**，选择“放到安装盘”，比较调整前后的空间。示例使用真实安装包的体积，磁盘可用量是模拟值。浏览器支持中文和英文。

　　在仓库目录中运行下面的命令。需要 Python 3.11 或更新版本。如果使用便携版，可以直接运行 **python wheelbudget.pyz --demo**。

~~~sh
python -m pip install .
wheelbudget --demo
wheelbudget https://github.com/openai/openai-agents-python --html report.html
wheelbudget . --html report.html
~~~

| 想检查什么 | 命令 |
| --- | --- |
| 尚未下载的公开 GitHub 仓库 | wheelbudget 仓库网址 --html report.html |
| 整个项目的锁定运行依赖 | wheelbudget 项目目录 |
| 常见的 requirements.txt 及其间接依赖 | wheelbudget requirements.txt --resolve --html report.html |
| 假设缓存和项目都放在 D 盘 | wheelbudget . --cache-dir D:/AI/cache --target D:/AI/project/.venv |
| 查看指定 PyTorch 安装包的体积 | wheelbudget --pypi torch==2.8.0 |
| 输出可用于 CI 的逐盘结果 | wheelbudget . --json |

　　项目可以提供 uv.lock 或 PEP 751 的 pylock.toml。读取 uv.lock 需要本机安装 uv，工具会离线导出锁定的运行依赖。可通过 --extra 名称选择额外功能。使用单个 wheel、HTTPS 直链或 --pypi 时，只检查指定包。匹配平台和架构以运行 WheelBudget 的 Python 为准。

　　普通 requirements 文件需要加 --resolve，由 uv 向配置的包索引查询，解析直接及间接依赖。该入口接受包名、版本条件、额外功能及环境标记。索引缺少独立元数据时，解析器可能下载对应包。报告中的远程读取量只统计后续成功检测的 wheel。遇到嵌套清单、本地源码或索引指令，可改用导出的锁文件。

　　粘贴公开 GitHub 仓库网址时，工具只取同一提交下的根目录清单，无需克隆或登录。可通过 --ref 指定版本，通过 --target 指定打算安装到哪里。此入口支持 PyPI 和 PyTorch 的发行文件主机，其他来源会列为待核实。私有项目或子目录可从可信的本地目录扫描。

## 怎样看结果

- **预计文件占用**包含缓存展开后的文件。安装目录在另一块盘上时，还要在安装盘预留一份副本。
- **含余量预算**考虑同盘共享失败后回退到复制、压缩包同时暂存，并默认在有写入的盘上预留 256 MiB。可用 --reserve-mib 修改。暂存位置默认跟随缓存，启动器另有下载目录时可指定 --staging。
- **空缓存 / 依赖已缓存**是两种假设，都从新建安装环境开始。热缓存情形假设所有选中的安装包都已缓存。
- **未能估算的项目**会单列原因，例如只有源码包或服务器拒绝分段读取。模型权重、解释器、源码构建和其他进程的写入会影响实际峰值。

　　工具只读取磁盘容量、安装清单和包目录。选择 --html 时会生成可离线打开的报告。实际安装和调整缓存由使用者决定。报告可能包含依赖名称及磁盘标签，分享前可以先核对。

　　退出码 0 表示预算充足或示例完成，1 表示已知占用就已超过空间，2 表示输入有误或估算不完整，3 表示文件预计装得下但预留空间偏小。[MIT 许可证](LICENSE)
