# 衢江区非遗馆智能平台 — 银河麒麟（ARM64）安装与使用手册

> 本文档面向衢江区非遗馆内部工作人员与管理员，不含任何服务器地址、密钥或内部业务数据。所有私有地址、模板、名录库与私有写作规范均由馆内离线私有数据包（`qj-ich-private-bundle.tar.gz`）单独下发。

## 1. 系统要求

- **硬件与系统**：麒麟 9000C 等 `aarch64 / arm64` 电脑，银河麒麟桌面版 V10 SP1（`glibc >= 2.31`）。
- **基础安装包**：`qujiang-ich-assistant-<版本>-linux-arm64.deb`（备用免安装包：`.AppImage`）。
- **离线依赖**　请管理员准备适用于 Python 3.8.10、Linux ARM64 的应用专用环境。Word 生成需要 `python-docx 1.1.2`、`typing-extensions 4.13.2`、`lxml 5.4.0`（`aarch64` 预编译轮子，范围 `>=5.4.0,<6.1`）和 `Pillow 10.4.0`。私有离线包已内置对应 `wheelhouse`，也可从本地依赖目录执行：
  ```bash
  python3 -m pip install --no-index --find-links ./wheelhouse -r /opt/qj-ich/mcp/docx-tools/requirements.txt
  ```
- **预览与名录**　桌面需要 `libxkbcommon-x11-0`。推荐随包准备 LibreOffice Writer、Poppler 的 `pdftoppm` 和宋体。请核对 `/opt/qj-ich/templates/activity/` 下由离线包注入的默认模板（`defaults.json` 中 `default_template`，默认回退 `default-template.docx`）、`/opt/qj-ich/knowledge/tokenizer.py` 和 `/opt/qj-ich/data/catalog.db`。SQLite 缺少 FTS5 时会改用普通文本匹配，检索可能变慢。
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
- 应用主程序：`/usr/bin/qujiang-ich-assistant`，请通过馆内启动器运行
- 启动器：`/usr/local/bin/qj-ich`（自动隔离状态目录、加载 `/etc/qj-ich` 托管策略、关闭自动更新、启用仅元数据审计）
- 运行时与名录库：`/opt/qj-ich/`（root 只读）
- 管理员维护 `/etc/qj-ich/defaults.json` 中的 `installed_role`，以及 `/etc/qj-ich/opencode.json` 中的角色策略、智能体和工具。四个角色均隐藏 Build 和 Plan。管理员仍可管理供应商。
- 馆内用户配置默认写在 `~/.config/qj-ich/opencode/opencode.json`。启动器应将 `OPENCODE_CONFIG_DIR` 指向其父目录，禁用项目配置。请保留原版 OpenCode 目录。出现 JSON 格式错误时请先备份并修复提示中的文件，程序会保留原文件。
- Word 默认只访问当前用户的 Documents、Desktop、Downloads 和已配置的 Rune 文档目录。管理员可用 `QJ_ICH_ALLOWED_ROOTS` 指定授权目录，在麒麟上用冒号分隔。系统模板仅供读取。每次预览生成独立目录，校对和只读角色的预览保存在原文档所在目录下的私有子目录中。

## 3. 启动与首次登录

1. 从开始菜单打开 **「衢江区非遗馆智能平台」**，或在终端执行 `qj-ich`。默认启用浅色 **「衢江非遗 · 素宣朱印」** 主题（可在「设置 → 外观」切换深色主题）。
   - 若遇到显卡黑屏/花屏/无法创建渲染窗口，请改用开始菜单中的 **「衢江区非遗馆智能平台（兼容渲染模式）」** 或终端执行：
     ```bash
     RUNE_CPU_FIRST=only qj-ich
     ```
2. 首次登录可直接点击首屏底部的 **「登录中心账号」** 或右上角标题栏 **「登录账号」** 按钮（也可在「设置 → 非遗中心账号」或输入 `/ich` 进入）。发起任意对话后，点击右上角 **「非遗工作台」** 或输入 `/ich` 可在右侧展开快捷面板。
3. 在「中心账号与同步」区域填入管理员提供的用户名与临时密码（中心 Hub 地址已由私有数据包自动预填），点击 **登录**。
4. **首次登录强制改密**：输入临时密码及至少 8 位新密码并保存。修改成功后将自动同步账号已分配的个人子 API Key（保存于 `~/.config/qj-ich/api_key.txt`，权限 `0600`）与最新模型清单。
5. 也可在终端手动执行登录与同步：
   ```bash
   python3 /opt/qj-ich/client/hub_sync.py login
   python3 /opt/qj-ich/client/hub_sync.py change-password
   python3 /opt/qj-ich/client/hub_sync.py sync
   python3 /opt/qj-ich/client/hub_sync.py status
   python3 /opt/qj-ich/client/hub_sync.py test
   ```

   已完成首次改密的账号可跳过 `change-password`。密码按提示输入。中心地址从管理员配置读取，跨机器访问请使用 HTTPS。换中心需重新登录。
6. 如果本机安装权限高于账号授权，同步会拒绝生效并清理托管密钥和配置。请管理员按提示用 `--role` 重装离线包。反过来，账号权限较高时仍以本机权限为上限。旧安装包提示角色未知时，请安排升级。
7. `has_api_key=false` 表示没有可用的本地密钥，请管理员核对分配状态后再同步。若配置或密钥文件缺失，重新同步会自动拉取。需要强制刷新可运行 `python3 /opt/qj-ich/client/hub_sync.py sync --force`。自检会区分必需项和可选项，密钥文件检查无法证明网关已接受该密钥。
8. 共用电脑时先结束任务，再运行 `python3 /opt/qj-ich/client/hub_sync.py logout`。若返回 `remote_revoked=false`，本机已退出，中心会话未确认撤销，请联系管理员核实。首次登录中心或切换身份会清理旧密钥，离线用户请事先确认可以重新领取。

> 若使用离线子密钥模式（不连接中心 Hub），由当前用户（**不要用 sudo**）保存管理员分配的子 Key：
> ```bash
> umask 077
> cfg="${QJ_ICH_CONFIG_DIR:-${XDG_CONFIG_HOME:-$HOME/.config}/qj-ich}"
> mkdir -p "$cfg"
> read -rs -p '请输入离线子密钥 ' key
> printf '%s' "$key" > "$cfg/api_key.txt"
> unset key
> chmod 600 "$cfg/api_key.txt"
> ```

## 4. 四大核心业务入口

先在输入框下方选择对应的活动文件夹或工作目录，再点击新建会话首屏的 **快捷标签**（或右侧 **「非遗工作台」** 面板），平台将自动切换至 **「执行」** 或 **「计划」** 智能体并按需调用对应馆内技能：

| 入口 | 对应智能体 | 默认模型档位 | 用途 |
| --- | --- | --- | --- |
| **填写活动材料** | `执行` | `ich/writer` | 扫描活动文件夹图片与文档，先追问缺失字段，再按标准格式生成 2 页活动记录与方案（默认 `overwrite=false`，不覆写已有成稿）。 |
| **写宣传推文** | `执行` | `ich/writer` | 基于活动素材与馆内名录输出公众号推文、新闻通稿或活动预告（含 3 个备选标题与发布前隐私核对清单）。 |
| **查非遗名录** | `计划` | `ich/default` | 只读检索馆内 1–10 批非遗名录与街区档案 SQLite FTS5 索引，逐条附带 `[出处：文件名 · 批次 · 位置]`。 |
| **校对已有文档** | `计划` | `ich/writer` | 只读核查已有活动 `.docx` 的字体字号、6/7 项编号、图片比例、跨页一致性与隐私合规。 |

## 5. 模型档位与隐私边界

- 所有智能体均通过虚拟档位（`馆内模型档位`：`默认档位` / `识图档位（私有）` / `撰稿档位` / `快速档位`）调用模型，无需关心底层模型名；管理员在中心后台发布新模型清单后，点击 **「刷新清单」** 即可生效。
- `ich/default`、`ich/writer`、`ich/vision` 要求供应商和模型均为私有级别，模型与变体不得另行指定网关。管理员须核实实际网关和部署位置。含照片、签到表或内部文稿的会话请勿切换至公有模型。
- 仅管理员可在中心后台增删外部模型供应商；普通编辑与复核账号无法自行接入外部模型。
- **审计日志**　仅上传时间戳、智能体、工具名、状态与耗时等允许的元数据，中心按登录账号归属。未登录事件单独归档。管理员可通过 `status` 查看待上传数量和死信数量。死信指多次失败或格式被拒、需要人工检查的记录。
- **受控联网**　普通编辑仅能通过 `qj-ich-search` 检索公开资料。查询词、网页路径、查询参数和重定向目标会检查常见敏感信息。网页连接仅使用已核验的公网地址。管理员显式配置的 SearXNG 检索入口可位于内网。发送前仍需人工去除姓名等隐私信息。

## 6. 管理员日常维护（中心主机）

1. 在本地主机上，模型引擎、多 Key 网关与中心 Hub 均仅监听 `127.0.0.1`，通过 `BasaltPanel` 统一启停。
2. 首次启动中心 Hub 后，初始随机管理员密码位于 Hub 数据目录的 `initial_admin.txt`；首次登录后台修改密码后该文件会自动删除。
3. 在中心后台可完成：新建/停用/删除成员账号（自动联动网关子 Key 启停与删除）、重置密码、轮换子 Key、发布模型清单版本、调整角色策略、按条件筛选并导出审计 CSV（已防公式注入）。
   - 管理员重置成员密码时会撤销旧会话并删除原网关子密钥。需要模型权限的成员请重新分配子密钥，再让成员改密、同步。若提示桥接失败，请先核对网关文件和密钥 ID，确认修复后重试。
   - 审计支持按页查看。CSV 每批最多 50,000 条，看到截断提示后请保持筛选条件不变，按「继续导出」直至完成。导出期间新增的记录在下一次新导出中查看。
4. 升级后请在离线主机重新执行 `ingest_catalog.py`，用新库替换原 `catalog.db` 并重新分发。旧库不会自行消除正文切块边界、文件名或标题中的个人信息。
5. **证书续期提醒**：定期在 `BasaltPanel`「连接测试」页检查 HTTPS 证书剩余天数，并在到期前续期。

## 7. 常见问题

- **Q：双击图标没反应、白屏，或提示 `libxkbcommon-x11.so.0 could not be loaded`？**
  先安装 X11 键盘依赖 `sudo apt-get install -y libxkbcommon-x11-0`；若仍遇到黑屏/花屏，请改用 **「衢江区非遗馆智能平台（兼容渲染模式）」**，或在终端执行 `RUNE_CPU_FIRST=only qj-ich` 查看日志。
- **Q：提示缺少 `python-docx` 或 `Pillow`？**
  请管理员按第一节检查离线依赖，使用实际启动 MCP 的 Python 执行 `python3 -c "import docx, PIL.Image, lxml.etree, typing_extensions"`，再运行 `hub_sync.py test` 核对各项结果。
- **Q：活动记录预览时第 1 页末行溢出成 3 页？**
  确认系统已安装宋体字体（`SimSun`；缺少宋体时 LibreOffice 回退到 `Noto Sans CJK SC` 会导致行高偏大），并检查「活动简介」「活动背景」「活动内容及流程」是否过长；可在 `计划` 模式核对后切至 `执行` 模式精简并重新生成。
- **Q：提示「当前用户不能修改 `/etc/qj-ich/opencode.json`」或角色变更未生效？**
  `/etc/qj-ich` 由 root 持有以防止普通账号越权；若调整了同事的离线角色（如 `readonly` → `editor`），请由管理员重新运行 `sudo bash install-kylin.sh --role <新角色>`。模型档位与个人子 Key 则由普通用户点击 **「刷新清单」** 写入 `~/.config/qj-ich/` 自动生效。
