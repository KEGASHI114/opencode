# 衢江区非遗馆智能平台 — 银河麒麟（ARM64）安装与使用手册

> 本文档面向衢江区非遗馆内部工作人员与管理员，不含任何服务器地址、密钥或内部业务数据。所有私有地址、模板、名录库与私有写作规范均由馆内离线私有数据包（`qj-ich-private-bundle.tar.gz`）单独下发。

## 1. 系统要求

- **硬件与系统**：麒麟 9000C 等 `aarch64 / arm64` 电脑，银河麒麟桌面版 V10 SP1（`glibc >= 2.31`）。
- **基础安装包**：`qujiang-ich-assistant-<版本>-linux-arm64.deb`（备用免安装包：`.AppImage`）。
- **可选依赖**（建议联网安装，用于 Word 生成与 PDF/PNG 预览；Ubuntu 20.04 / 银河麒麟 V10 软件源不含 `python3-docx`，需通过 `pip3` 安装）：
  ```bash
  sudo apt-get update
  sudo apt-get install -y python3 python3-pip python3-lxml python3-pil libxkbcommon-x11-0 libreoffice-writer poppler-utils
  sudo pip3 install -i https://pypi.tuna.tsinghua.edu.cn/simple "python-docx>=1.1.0,<2.0"
  ```
- **推荐字体**：系统如缺少宋体，请按馆内合规方式安装宋体字体（`SimSun`）；仅装 `fonts-noto-cjk` 时 LibreOffice 会回退到行高略大的 `Noto Sans CJK SC`，预览时可能把第 1 页表格末行挤到第 2 页（在已装宋体的 WPS / Word 中仍为 2 页）。

## 2. 一键安装（离线包 + .deb）

将 `.deb` 与馆内下发的 `qj-ich-private-bundle.tar.gz` 放在同一目录后解压安装：

```bash
tar -xzf qj-ich-private-bundle.tar.gz
cd qj-ich-private-bundle
sudo bash install-kylin.sh \
  --deb ../qujiang-ich-assistant-*-linux-arm64.deb \
  --role editor
```

可选角色（`--role`）：
- `editor`（默认）：活动材料填写、宣传文案撰写、名录检索、受控联网查询、文档校对。
- `reviewer`：只读校对与名录检索，**禁止**写入/生成活动 Word 与联网搜索。
- `readonly`：仅限名录检索与只读查看，禁止写入与联网。
- `admin`：完整管理权限（可自定义模型与开发工具）。

安装完成后，程序与配置位于：
- 应用主程序：`/usr/bin/qujiang-ich-assistant`（与原版 OpenCode 完全隔离，互不冲突）
- 启动器：`/usr/local/bin/qj-ich`（自动隔离状态目录、加载 `/etc/qj-ich` 托管策略、关闭自动更新、启用仅元数据审计）
- 运行时与名录库：`/opt/qj-ich/`（root 只读）
- 系统托管配置：`/etc/qj-ich/`（root 只读）

## 3. 启动与首次登录

1. 从开始菜单打开 **「衢江区非遗馆智能平台」**，或在终端执行 `qj-ich`。默认启用浅色 **「衢江非遗 · 素宣朱印」** 主题（可在「设置 → 外观」切换深色主题）。
   - 若遇到显卡黑屏/花屏/无法创建渲染窗口，请改用开始菜单中的 **「衢江区非遗馆智能平台（兼容渲染模式）」** 或终端执行：
     ```bash
     RUNE_CPU_FIRST=only qj-ich
     ```
2. 首次登录可直接点击首屏底部的 **「登录中心账号」** 或右上角标题栏 **「登录账号」** 按钮（也可在「设置 → 非遗中心账号」或输入 `/ich` 进入）。发起任意对话后，点击右上角 **「非遗工作台」** 或输入 `/ich` 可在右侧展开快捷面板。
3. 在「中心账号与同步」区域填入管理员提供的用户名与临时密码（中心 Hub 地址已由私有数据包自动预填），点击 **登录**。
4. **首次登录强制改密**：输入临时密码及至少 8 位新密码并保存。修改成功后将自动同步个人子 API Key（保存于 `~/.config/qj-ich/api_key.txt`，权限 `0600`）与最新模型清单。
5. 也可在终端手动执行登录与同步：
   ```bash
   python3 /opt/qj-ich/client/hub_sync.py login --username <你的用户名>
   python3 /opt/qj-ich/client/hub_sync.py sync
   python3 /opt/qj-ich/client/hub_sync.py test
   ```

> 若使用离线子密钥模式（不连接中心 Hub），由当前用户（**不要用 sudo**）保存管理员分配的子 Key：
> ```bash
> mkdir -p ~/.config/qj-ich
> printf '%s' '你的子Key' > ~/.config/qj-ich/api_key.txt
> chmod 600 ~/.config/qj-ich/api_key.txt
> ```

## 4. 四大核心业务入口

先在输入框下方选择对应的活动文件夹或工作目录，再直接点击新建会话首屏（或右侧 **「非遗工作台」** 面板）中的四张快捷任务卡：

| 入口 | 对应智能体 | 默认模型档位 | 用途 |
| --- | --- | --- | --- |
| **填写活动材料** | `活动材料专员` | `ich/writer` | 扫描活动文件夹图片与文档，先追问缺失字段，再按标准格式生成 2 页活动记录与方案（默认 `overwrite=false`，不覆写已有成稿）。 |
| **写宣传推文** | `宣传文案专员` | `ich/writer` | 基于活动素材与馆内名录输出公众号推文、新闻通稿或活动预告（只读，含 3 个备选标题与发布前隐私核对清单）。 |
| **查非遗名录** | `名录台账助手` | `ich/fast` | 只读检索馆内 1–10 批非遗名录与街区档案 SQLite FTS5 索引，逐条附带 `[出处：文件名 · 批次 · 位置]`。 |
| **校对已有文档** | `材料校对员` | `ich/writer` | 只读核查已有活动 `.docx` 的字体字号、6/7 项编号、图片比例、跨页一致性与隐私合规。 |

## 5. 模型档位与隐私边界

- 所有智能体均通过虚拟档位（`馆内模型档位`：`默认档位` / `识图档位（私有）` / `撰稿档位` / `快速档位`）调用模型，无需关心底层模型名；管理员在中心后台发布新模型清单后，点击 **「刷新清单」** 即可生效。
- `ich/vision` 档位默认强制要求 `privacy_tier: "private"`，防止现场照片与签到表被发送至公有云模型。
- 仅管理员可在中心后台增删外部模型供应商；普通编辑与复核账号无法自行接入外部模型。
- **审计零正文**：审计队列仅记录时间戳、用户名、角色、智能体、工具名、状态与耗时等元数据，**绝不**上传聊天正文、提示词、图片、手机号或身份证号。
- **受控联网**：`qj-ich-search` 工具会在出网前自动拦截手机号、身份证号、邮箱、内网 IP、密钥与签到表词条，并屏蔽所有内网/本机 SSRF 地址。

## 6. 管理员日常维护（中心主机）

1. 在本地主机上，模型引擎、多 Key 网关与中心 Hub 均仅监听 `127.0.0.1`，通过 `BasaltPanel` 统一启停。
2. 首次启动中心 Hub 后，初始随机管理员密码位于 Hub 数据目录的 `initial_admin.txt`；首次登录后台修改密码后该文件会自动删除。
3. 在中心后台可完成：新建/停用/删除成员账号（自动联动网关子 Key 启停与删除）、重置密码、轮换子 Key、发布模型清单版本、调整角色策略、按条件筛选并导出审计 CSV（已防公式注入）。
4. 更新馆内名录库时，在离线主机重新执行 `ingest_catalog.py`（默认自动脱敏手机号与身份证号），并重新构建 `qj-ich-private-bundle.tar.gz` 下发。
5. **证书续期提醒**：定期在 `BasaltPanel`「连接测试」页检查 HTTPS 证书剩余天数，并在到期前续期。

## 7. 常见问题

- **Q：双击图标没反应、白屏，或提示 `libxkbcommon-x11.so.0 could not be loaded`？**
  先安装 X11 键盘依赖 `sudo apt-get install -y libxkbcommon-x11-0`；若仍遇到黑屏/花屏，请改用 **「衢江区非遗馆智能平台（兼容渲染模式）」**，或在终端执行 `RUNE_CPU_FIRST=only qj-ich` 查看日志。
- **Q：提示缺少 `python-docx` 或 `Pillow`？**
  先安装系统依赖 `sudo apt-get install -y python3-pip python3-lxml python3-pil`，再用清华源安装 `python-docx`：`sudo pip3 install -i https://pypi.tuna.tsinghua.edu.cn/simple "python-docx>=1.1.0,<2.0"`（也可使用 `-r /opt/qj-ich/mcp/docx-tools/requirements.txt`）。
- **Q：活动记录预览时第 1 页末行溢出成 3 页？**
  确认系统已安装宋体字体（`SimSun`；缺少宋体时 LibreOffice 回退到 `Noto Sans CJK SC` 会导致行高偏大），并检查「活动简介」「活动背景」「活动内容及流程」是否过长；可让 `材料校对员` 或 `活动材料专员` 精简后重新生成。
- **Q：提示「当前用户不能修改 `/etc/qj-ich/opencode.json`」或角色变更未生效？**
  `/etc/qj-ich` 由 root 持有以防止普通账号越权；若调整了同事的离线角色（如 `readonly` → `editor`），请由管理员重新运行 `sudo bash install-kylin.sh --role <新角色>`。模型档位与个人子 Key 则由普通用户点击 **「刷新清单」** 写入 `~/.config/qj-ich/` 自动生效。
