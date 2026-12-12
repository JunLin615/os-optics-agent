# 升级与卸载

[OS Optics Agent](../../README.md) · [English](../en/upgrade-uninstall.md) · 简体中文

OS Optics 是一个便携文件夹，不会向系统安装任何东西：没有安装程序、没有服务、没有系统级设置。它的进程把设置、密钥、缓存、
临时文件和日志都保存在 `data/` 下（如果设置了 `OSO_DATA_DIR`，则在该文件夹下）。

## 升级

1. 停止 OS Optics（在其控制台窗口按 Ctrl+C，或关闭窗口）。
2. 把新版本解压到旧版本旁边，例如 `C:\OSO\OSO-<new>-win-x64` 与 `C:\OSO\OSO-<old>-win-x64` 并列。解压前先校验 `.sha256`。
3. 新版本首次启动之前，把以下内容从旧的 `data/` 复制到新的 `data/` 中：

   | `data/` 下的路径 | 内容 |
   | --- | --- |
   | `dsh/.credentials.yaml` | 你的 API 密钥 |
   | `dsh/.env` | 可选的运行时设置 |
   | `dsh/profiles/web/cordis.patch.yml` | 你的模型设置 |
   | `dsh/sessions/`、`dsh/storages/` | 你的工作台会话 |
   | `oso/lan-model-hosts.txt` | 需要绕过代理的局域网模型主机 |
   | `workspace/` | 你的设计、计算结果和交付物 |

   保留新版本自带的 `dsh/profiles/web/package.json` 和 `node_modules`：它们属于新版工作台。
4. 启动新版本，确认模型、会话和工作区都在。
5. 新版本工作正常后，删除旧文件夹。

如果用 `OSO_DATA_DIR` 把数据放在别处：每次启动只会向该文件夹复制其中尚不存在的文件，所以旧版本放在那里的工作台文件会保留下来。
请为新版本指定一个新的空 `OSO_DATA_DIR`，并在首次启动前把上表中的内容复制进去。

## 卸载

1. 停止 OS Optics。
2. 复制需要保留的内容：设计在 `data/workspace/`（或你用 `--workspace` 指定的文件夹），密钥在 `data/dsh/.credentials.yaml`。
3. 删除 OS Optics 文件夹。如果设置了 `OSO_DATA_DIR`，也删除该文件夹。

由于没有安装任何东西，所以没有卸载程序，Windows 的 **应用** 列表中也没有需要删除的条目。浏览器可能保留了 `127.0.0.1` 上工作台
的网站数据，如需要可在浏览器设置中清除。
