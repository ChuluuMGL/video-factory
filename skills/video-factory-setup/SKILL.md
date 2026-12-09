---
name: video-factory-setup
description: Install, configure, resume, inspect and repair a self-hosted Video Factory deployment across three first-class routes - the v0.3 n8n-free local resident engine on macOS/Linux, portable or existing n8n integration, and the Ubuntu PostgreSQL/n8n full stack. Keep installation, project configuration, Feishu identity, paid model execution and human acceptance strictly separate.
---

# Video Factory 安装与维护

这是 Video Factory 的安装与维护 Skill。首次进入先识别用户的运行条件与偏好，在**三条并列的一等安装路线**中选择，不预设每位用户都要搭 n8n 或新购 Ubuntu 服务器：
1. **无 n8n 本机常驻路线（v0.3，macOS / Linux）**：不会搭 n8n、不租服务器时，用 `scripts/install_local_kernel.py --mode business` 在本机一键建立独立环境、SQLite 加密账本与常驻引擎（`vf-setup` / `vf-run` / `vf-agent` 及 `launchd` / `systemd` 用户服务）。
2. **便携 / 已有 n8n 路线**：保留并接入已有的 Node.js / Docker / 服务器 n8n，或在本机安装便携 n8n（`scripts/portable_n8n.py welcome`）。
3. **服务器完整栈路线（Ubuntu 24.04 x86_64）**：通过固定发行包部署产品服务、PostgreSQL、自带 n8n 与私网 Runner（`start.py` / `setup-run`）。

同一客户可在已有底座上新增项目。Skill 是 Agent 的安装维护指南，飞书 Base 原任务表始终是团队日常入口。全流程必须将**环境安装、项目配置、飞书身份、付费模型执行、人工验收**五者在文案与回执中清晰分离。产品边界见随包 `docs/product/PRODUCT_SHAPE.md`。

## 开始前

0. 从安装页面或首次对话进入时，先读 [首次进入与获取发行版](references/start.md)。向用户提供首次部署、新增项目、续接、检查修复四种入口。**首次部署先运行或照着 `scripts/choose_install_path.py` 的三个问题询问**：打算不装 n8n 直接用本机常驻引擎还是使用/接入 n8n、飞书应用/Base 是否已有、产品执行服务打算放在哪里。该脚本只读识别环境，不安装软件、不收密钥、不扫远端。已有 n8n 时保留原实例与凭据，不建第二套 n8n；不会搭 n8n 且在 macOS / Linux 上时直接引导无 n8n 本机常驻路线。安装结束或暂停均按 [交接模板](references/handoff.md) 报告。
   - 若用户只想做**零密钥本地假模型演练**（不连飞书、不调真实模型），使用 `scripts/install_local_kernel.py --mode fake-only --root <全新目录>`（详见仓库 `docs/product/LOCAL_FAKE_INSTALL.md`）；注意单装 `skills/video-factory-setup/` 目录不含安装脚本本身，需从公开 `v0.3.0` 固定归档（推荐）或仓库根目录 `scripts/install_local_kernel.py` 获取；假模型目录绝不能转换成真实业务项目。
1. 读取 [操作流程](references/operations.md) 或 [本机无 n8n 常驻指南](references/local-business.md)，定位请求属于安装、续接、增量改配置、新项目、检查还是恢复。沿用当前会话已授权对象；目标不明时先做只读核对，不猜测目录或主机。
2. 先读 [平台与模型矩阵](https://github.com/ChuluuMGL/video-factory/blob/main/docs/product/PLATFORMS_AND_MODELS.md)，明确告知所选路线的系统要求与模型范围：**v0.3 无 n8n 本机常驻**要求 macOS、Linux 或 Windows WSL2 与 Python 3.11+（Windows 原生 CMD/PowerShell 暂不支持运行 `install_local_kernel.py`，会以退出码 `2` 终止；Windows 原生同事可直接安装本 Skill 并通过 Node.js 22+ 远程连接团队受控 MCP 排障，或在本机走便携 n8n）；**已有 / 便携 n8n**按 [现有 n8n 路线](https://github.com/ChuluuMGL/video-factory/blob/main/docs/product/EXISTING_N8N_INTEGRATION.md) 只读预检 API 与飞书；**Ubuntu 完整栈**要求 Ubuntu 24.04 x86_64、Python 3.12 + venv、root、本地 Docker/Compose，并核对可信 SSH 主机指纹。
3. 核对固定版本、来源提交、归档 SHA256 与清单 SHA256（或 v0.3 候选 wheel 的 SHA256），先校验再执行。校验值须来自可信交付记录；v0.3.0 固定归档包含 `scripts/install_local_kernel.py` 和核心 wheel。a41 等旧固定包缺少该入口时，请引导获取带安装器的经核验版本。
4. 只使用对应安装目录生成的启动器或 CLI 绝对路径。不要把 `isolated/vf` 或旧 canary 当作客户安装器；不建中央客户库、不自动启动旧 ECS、不另租服务器。

## 无 n8n 本机常驻路线（v0.3 一键安装与常驻运维）

完整步骤与字段契约见 [本机无 n8n 常驻指南](references/local-business.md) 及 [本机业务配置文档](https://github.com/ChuluuMGL/video-factory/blob/main/docs/product/LOCAL_BUSINESS_SETUP.md)。五道边界逐步推进，不在一步内混淆：

1. **一键安装独立环境（不收密钥、不启服务）**：在 macOS / Linux（Python 3.11+）核验并解压 v0.3.0 归档后，执行 `python3 -I scripts/install_local_kernel.py --mode business --root "$HOME/VideoFactory" --manifest-sha256 TRUSTED_MANIFEST_SHA256`。清单摘要取自可信交付记录。默认下载当前平台的二进制依赖，离线时使用 `--wheelhouse <本机完整依赖目录>`。`--root` 必须是父目录已存在的全新无符号链接绝对路径。安装器创建 `0700` 目录、符号链接 `venv`（兼容 macOS `uv`/独立 Python，请保留基础解释器）及 `vf-setup`、`vf-run`、`vf-agent` 三个固定启动器。回执 `installed=true`、`configuration_complete=false`、`real_model_calls=0`。
2. **项目配置与参考图自动托管**：Agent 可协助准备仅含非秘密字段的私有计划（如 `$HOME/vf-local-config/project.json`，目录 `0700`、文件 `0600`）并用 `<安装目录>/vf-setup --plan <计划文件> --check` 离线校验；或由本人在真实私有终端运行 `<安装目录>/vf-setup --plan <计划文件> --interactive --bind`。管理员密码（至少 14 位）、飞书 App Secret、DeepSeek 脚本 Key、MiniMax 视频 Key 仅通过隐藏 TTY 或本人 `0600` 文件输入，写入 `runtime.sqlite3` 与 `master.key`（`0600`）。配置视频（`MiniMax-H3`，`cn`/`global`）时，参考图可直接从普通可读目录选取（PNG/JPEG/WebP，单张 ≤30 MiB，每 SKU 1–9 张合计 ≤45 MiB）；向导校验无符号链接与 SHA-256 后自动复制到 `<安装目录>/business/references/<project>/<sku>/` 私有素材区（目录 `0700`、文件 `0600`），原图保留不动。
3. **停机增量改配置与补配视频**：
   - **增量更新商品、参考图与成员**：先正常停止该目录正在运行的服务，编辑私有计划 JSON 后重跑 `<安装目录>/vf-setup --plan <计划文件>`。已存加密凭据自动复用，无需重输 Key；可更新 `products`（SKU、名称、`truth_source` 卖点规格）、参考图（自动重验并托管）及 `binding` 的 `submitters`/`reviewers`。历史任务与审核记录保留，审计记录变更前后 `plan_sha256`，自动吊销旧员工短期授权并使未提交的待执行批准失效；已绑定的飞书租户/Base/表、`app_id`、`billing_owner` 和视频 `region` 保持不可变。
   - **脚本跑通后补配视频**：首次视频选 `skip`（`video: null`）的项目，停机后保留原计划文件，复制新计划仅补齐 `video`，运行 `<安装目录>/vf-setup --previous-plan <原计划> --plan <新计划>` 并隐藏输入视频 Key，保留已审脚本与原表绑定（`video_added=true`）。
4. **飞书官方身份授权与原表审核启用**：`--bind` 仅打开飞书官方授权页验证本人身份并只读核对四个映射文本字段（`feishu_binding_verified=true`）。随后先运行 `--native-plan` 审阅原表字段与订阅变更计划，确认专用应用无其他长连接接收器后，用 `--enable-native <计划哈希> --dedicated-app` 启用（`native_review_enabled=true`）。
5. **常驻运行、`launchd` / `systemd` 启停与逐单付费审批**：
   - **前台常驻与 Codex 接入**：先运行 `<安装目录>/vf-run inspect --plan <计划文件>` 取得 `plan_sha256`，再运行 `<安装目录>/vf-run start --plan <计划文件> --expect-plan <plan_sha256>`。默认只读常驻（`127.0.0.1:8788`），停机立即撤销本次会话连接；外部 Codex 仅凭返回的 `connection.json` 调用 `<安装目录>/vf-agent`（如 `capabilities`、`status`、`tasks`、`project_stats`、`list_failures`），不接触管理员口令或模型 Key。`--allow-plans`（需本人飞书授权）与 `--execute-approved`（须配 `--max-runtime <秒>` 或 `--hours 1..168`，且 `start` 加 `--dedicated-app`）必须显式分级开启；每笔脚本或视频模型调用仍须负责人独立执行 `vf-run approve-script` / `approve-video --accept-provider-charges` 确认。管理员另可用 `vfctl workbench-delegate issue|revoke` 签发项目限定的短期工作台角色凭证。
   - **用户级后台常驻（`launchd` / `systemd`）**：先用相同参数跑 `vf-run inspect` 拿到 `plan_sha256`，再用 `<安装目录>/environment/bin/vfctl local-service render` 生成 `0600` 服务文件（回执 `enabled=false`，不静默注册开机自启，不失败自动重试）：macOS 输出到 `~/Library/LaunchAgents/com.video-factory.<name>.plist`，Linux 输出到 `~/.config/systemd/user/video-factory-<name>.service` 并执行 `systemctl --user daemon-reload`；随后使用 `vfctl local-service start|status|stop --name <name>` 启停与查状态。每次修改配置、补配视频或账本任务状态变化后，必须重新 `inspect` 并重新 `render`。项目 API 权限不替代同一 OS 账户的 Shell 隔离；真实飞书闭环、退出重登与真人表内审核仍须独立验收。

## 便携安装与已有 n8n 接入（a37 测试版）

便携视频参考图支持「参考图附件」的候选接入（JPEG/PNG/WebP，合计最多 20 MiB）和原有 HTTPS 链接，合计最多 9 张；附件在模型调用前由 n8n 按本行权限读取并校验，不需要用户把图片公开。附件读取已通过四平台合成回归与真实飞书原图校验；一次明确授权的真实 H3 提交、查询及飞书待审核写回已完成。成片实测 6.584 秒、768×1344，与请求的 6 秒、9:16 有差异；维护者已接受本次流程测试，未将成片质量与精确规格作为通过条件。不能据此声称自动生产已交付。保留实际下载权限错误，不擅自扩权。

完整 Skill 提供实际执行脚本 `scripts/portable_n8n.py` 和通用工作流模块 `scripts/n8n_workflows.py`。便携路线优先运行 `welcome` 连续向导：先连接或安装 n8n，再复用项目凭据完成 Base 检查、字段准备及脚本/视频/恢复流程导入。续接沿用原目录、地址和项目标识；不要让用户逐个工作流重新输入同一把 Key。凭据轮换在 n8n Credentials 显式处理。按 [便携安装说明](https://github.com/ChuluuMGL/video-factory/blob/v0.1.0a38/docs/product/PORTABLE_N8N.md) 区分本机安装与已有实例接入；不要将候选的合成测试说成稳定发行或全业务验收。已有实例优先通过 `welcome` 连续配置，`check/connect` 仅作分步排障，不强制新装 Ubuntu。原生安装超时先检查磁盘和网络，保留原目录续接；必要时在子命令前显式设置 `--dependency-timeout 2400`，不要删除数据重装。收费入口需先完成本项目的真实负责人事件验收，再按单次计划显式启用。

负责人身份与费用确认使用 `portable_approval.py` 和官方长连接 `portable_events.py`，先按 [负责人确认指南](https://github.com/ChuluuMGL/video-factory/blob/v0.1.0a38/docs/product/PORTABLE_BILLING_APPROVAL.md) 做零费用验收。不能用可编辑人员列、最后修改人或状态文字充当操作人认证。不得跳过真实事件验收直接启用付费入口；同一应用已有其他长连接时先处理分流冲突，不擅自停用其他项目。 更换模型、接口或参数后必须重新准备并确认费用计划；不得把旧确认迁移给新配置。升级前保留执行回执，未知提交先对账。

便携后台自启使用 `scripts/portable_service.py`，支持 `install/status/start/stop/restart/uninstall`。只接管本安装器创建的原生 n8n；已有实例保持原管理方式。桌面端明确告知是“当前用户登录后启动”，Linux root 才是系统开机启动，普通用户不自动开启 linger。事件服务必须先核对同一应用无其他接收器，才传 `--exclusive-app`；不因开机自启擅自启用收费工作流。安装成功回执与接收器均等待 n8n `/healthz/readiness`；不能将 `/healthz` 的进程存活视为数据库就绪。安装后读取 OS 状态、重启后检查数据与事件回执；卸载注册保留所有业务数据。向导交接记录为 `bindings/handoff-PROJECT.json`，不要把“后台进程运行”写成业务验收通过。自启生命周期已通过对应四平台 CI；整机重启、桌面重新登录与独立安装的当前结果见 `docs/product/COMPLETION_WORK.md`，固定发行包能力以版本回执为准。

## 安装、配置与接入

- 读取 [完整安装路径](references/complete-install.md) 并核对固定发行包。已有的常驻网页审核实现不是默认安装步骤；不得为了完成安装而部署网页或配置业务子域名。

- 按操作流程安装 CLI；JSON 的 `cli_installed` 只说明 CLI。普通安装不启动服务、不安装 Docker、不修改客户原版本。
- 人工使用 `setup-run` 欢迎向导，在真实私有 TTY 中隐藏输入密码/App Secret。Agent 不代收秘密到聊天、命令参数、答案文件、日志或 Git。飞书本人授权在飞书完成，回到终端核对绑定计划；不部署产品网页。确实无法提供私有 TTY 时才显式启用只监听 loopback 的一次性输入页，并通过可信 SSH 隧道交给用户；不得放在公开域名或官网。
- Agent 自动填非秘密配置使用 `setup --json` 返回的 `next_question.input_schema`，逐题提交答案和当前 `revision`。不要把终端提示的 SKU 文件路径当作 Agent JSON 数组，不缓存旧字段格式。
- 同客户新项目用独立 session + `--from-session`，复用同一 stack；不同客户不能复用。目标变化后重新核对绑定与计划。
- 默认飞书 Base + n8n。a25 支持新建（默认）及绑定；新建选择 test / production、位置和员工身份，授权后审阅字段及初始化内容，再创建并回读实际 ID。绑定路径需要已有表/字段 ID。模型选择是配置意图，不能据此宣称所有模型已支持、已验证或已开始生成。
- 飞书连接完成后停止 Setup，回读 Base 和人员。发布含 `feishu-review` 的固定版本后，核对专用飞书应用对目标 Base 的管理权限，以及应用身份和用户身份的 `bitable:app`、应用身份的 `docs:event:subscribe`；先按随包 `docs/product/FEISHU_NATIVE_REVIEW.md` 启动私网 runner，由管理员在私有终端启用 Base 订阅。原任务表的“状态”必须是包含六个审核状态的单选列；旧文本列先核对整列数据再迁移，不能直接覆盖。首次配置随后在开发者后台添加记录变更事件、选择长连接并发布；已有事件核对配置，不因升级重复删除。用真实 Base 的非审核测试变更核对事件日志、服务器队列和处理回执。员工只在原任务表看稿、填意见并从单选状态中选择通过或退回，不使用终端。当前已交付版的 `stack-feishu-session` 仍只验证授权、导入与本地账本，不能代替员工流程。可选 `base-results` 是另一张结果快照表，不是审核入口。真实事件与真人验收通过前，不得称项目可供员工日常使用。
- 需要 n8n 自动推进已批准任务时，另行审阅并部署项目私网 `runner`，再执行 `production-setup`。它不开放员工网页或公网端口；具体步骤和未验收边界见[完整安装路径](references/complete-install.md)。

## 故障与验收

- 先查 [工作流排障与精准修复规则手册](references/repair-playbook.md) 与 [检查与修复入口](references/troubleshooting.md)，按“今日巡检 → 任务日志（`inspect_task_logs`）→ 引擎健康（`inspect_workflow_health`）或 n8n 节点（`inspect_n8n_workflow`）→ 精准分流修复”只读核对当前 CLI 版本、Setup、stack 状态及准确错误码，再判断失败层。同事可通过本机 Codex / Claude / Cursor 挂接 `employee-mcp` / `project-mcp` 自主排查；员工可只读排查、预审改稿、修复受控失败任务和创建 n8n 停用预览副本，生产 n8n 正式保存、付费视频批准、核心配置变更及 `submission_unknown` / 飞书 `1254002` 对账须由管理员确认执行（对应白名单文档见随包 `docs/product/REPAIR_PLAYBOOK.md`）。不要重装覆盖未知状态或直接改数据库“修正”为成功。已有 Issue 只是线索，不能代替本机回读；新问题由 Agent 准备脱敏复现，交客户或实施人员审核后提交。
- 遇到 `DOCKER_ADDRESS_POOL_EXHAUSTED`，只读核对 Docker 网络及连接容器；只清理确认无容器且可重建的旧测试网络，再续接原 session。容器未启动时不得称飞书已授权。
- 新建 Base 回执保存在客户数据库。读取失败后用原 session 续接；创建结果未知或恢复了未完成检查点时，读取 `setup-feishu status` 并核对远端，禁止直接清理日志重建。详见随包 `docs/product/BASE_CREATION.md`。
- 已完成绑定的 Base 续接应保留用户后续修改的商品内容和测试任务脚本；核对原记录及 SKU、任务编号。身份字段或记录缺失时停止对账，不把内容改回初始化值。
- 发起脚本生成前检查固定发行 CLI 是否支持 `stack-feishu-session generate-script`；a33 尚不支持。支持时只读取用户指定的原任务表记录，核对真实 SKU、创作要求和版本，本人飞书授权并确认单次付费计划后入队。不得启用旧网页代替此入口；脚本及成片人工审核始终留在原表。按随包 `docs/product/FEISHU_BRIDGE.md` 操作，未知提交不得重复生成。
- 已存在同版本 CLI 可校验复用；半安装 CLI 目录保留，改用新的空前缀诊断安装。客户 stack 与 session 必须放在 CLI 目录之外。
- `setup-run` 退出后使用原 session/stack 续接。恢复、升级及停机备份需依照用户已授权的具体对象和停机范围；未获授权时先给出具体计划，不自行扩展授权。
- 模型提交、付费重试、员工审核、外部发布分别遵循用户授权；安装或修复指令本身不包含这些动作。未知模型提交不得重发，先查询已有供应商回执。
- 配置脚本密钥时，核对实际 CLI 是否包含只读认证预检；不要用模型生成来测试 Key。支持预检且私网 Runner 已运行时，认证失败应保留旧凭据、报告错误码，不继续提交。认证通过只证明该 Key 可读取配置模型，不证明余额或真实生成完成。
- 审核字段接入后需要继续配置模型和调度时，先检查 `feishu-review enable --help` 是否包含 `--configure-models`。支持且本轮这些步骤已获授权时，使用连续向导复用同一内存中的短期管理认证；退出撤销，不保存密码或管理员 token 到文件。未支持的旧版本仍按独立向导操作，不能虚构已复用授权。
- 明确认证拒绝且没有供应商回执时，更换密钥、接口区域或升级官方接口地址后，可按 `docs/product/WORKER_USAGE.md` 使用 `stack-worker recover-auth`。中国区固定为 `api.minimax.cn`，国际区为 `api.minimax.io`。保留失败尝试与原人工审核，重新核对并批准执行计划；恢复本身不会付费提交，不能用于结果未知或已有回执的任务。
- 输出阶段证据：`CLI 安装 / 服务启动 / 项目导入 / 飞书真实接入 / 任务执行 / 真人验收`。逐项记已通过、失败或未执行，并注明证据来源。绿色 CI、Mock OAuth、`plan_ready` 或 `business_ready=false` 不表示客户业务已验收。
- 结束给出当前版本、确切对象、完成步骤、剩余缺口和可续接命令；不输出秘密、一次性管理员链接或完整敏感日志。

## 结果同步注意

仅在实际 CLI 支持 `base-results` 时，按安装包内 `docs/product/BASE_RESULTS.md` 检查版本、项目和最小权限。a31 不含此能力。结果同步默认关闭，未知上传或恢复检查点须停止并核对，不能清日志重试；未完成真实验收前不向客户承诺该项目已跑通。

## 已有便携项目升级（从 a38 起提供）

使用同一绑定目录，先停止本项目事件接收器并用 `approval-disable` 暂停原入口；核对正在执行的任务回执。执行 `portable_n8n.py --root <原绑定目录> upgrade-plan --url <原 n8n 地址> --project <原项目>`，向用户展示项目、工作流数量、变更数及计划摘要。明确确认该计划后，执行 `upgrade-apply` 的同样参数并加 `--expect-plan <完整摘要>`。API Key 只在隐藏终端输入。升级只修改已有关闭工作流并保留凭据引用、ID、Webhook 与账本；不创建表、不调用模型、不自动启用。未完成费用计划先用原 `approval-cancel` 逐条取消，未知执行先对账。PUT 结果未知时只能续接同一计划回读，不能删检查点或重新导入；读回仍是旧值也不自动重试。完成后做零费用检查，再明确恢复接收器和入口。旧版本不支持此命令时，不要删除绑定文件绕过校验。

## 便携多脚本模型（a40 起）

仅当完整 Skill 中包含 `scripts/portable_models.py` 时，`welcome` 才提供脚本供应商选择。这组配置从 a40 起提供，不在 a37 / a38 固定包；按 `docs/product/PORTABLE_SCRIPT_MODELS.md` 核对范围。续接沿用原模型和凭据；不同供应商使用独立项目及凭据，不能猜测 Key、改接口后沿用旧费用确认。其他模型尚需本项目真实验收，不把历史项目或合成测试说成已通过。

### 便携视频模型（a40 起）

a40 的 welcome 支持 MiniMax、Seedance、万相、可灵的明确区域选择，分步命令增加 `--video-provider` / `--video-model`。Seedance 2.0/2.5 必须按现有 Key 所属账号已开通的版本选择；不因缺少某个版本要求新建 Key，不自动开通或换模型重试。H3 有既有真实验收，Seedance 2.0 已完成一次独立生成、回写与完整解码，保持待本人审核；可灵、2.5 和万相尚未完成真实闭环。按 `docs/product/DELIVERY_A40_RESULT.md` 核对，不能按接口兼容直接宣布可生产。新路线需要一张 PNG/JPEG 飞书首帧附件；不同供应商新建项目，沿用原项目时不重填 Key。详情见 `docs/product/PORTABLE_VIDEO_MODELS.md`，不属于 a38 固定包。

a41 的视频查询在 queued/running 时返回明确 pending 回执。查询失败只核对原任务，不重新生成。可灵 `429 / 1102` 须由管理员核对对应 API 资源包，不能通过清锁或重复提交解决。详见 `docs/product/DELIVERY_A41_RESULT.md` 和 `docs/product/TROUBLESHOOTING.md`；客户以已发布版本为准，旧项目须按原地升级指引显式更新。

### Seedream 视频参考图（a40 起）

仅当完整 Skill 包含 `scripts/portable_images.py` 时，welcome 才可配置独立图片凭据与关闭状态的图片流程。使用一张 PNG/JPEG 飞书参考附件，在「图片要求」填写场景；指定负责人确认图片费用计划后仅生成一张，写入「生成图片」等待飞书人工审核。原图保留；审核通过后，由操作者把选定图片放到视频任务参考附件，再另行确认视频费用。未知生成/上传结果不重发。详见 `docs/product/PORTABLE_IMAGES.md`；不属于 a38 固定包。本轮一次真实生成、附件回写与完整解码已通过，保持待本人审核；不据此宣称已投产。

## 客户远程部署与 Agent 接管

代客户安装、远程输入失效、旧服务器隔离、第三方平台身份核对或客户自己的 Codex 接管时，读取 [客户远程安装与接管](references/customer-remote.md)。沿用授权 SSH/API，先盘点既有网站与数据库。使用 [交接模板](references/handoff.md) 给客户保存准确运行版本、目录、入口、启用状态和待验步骤；不把官网或常驻员工网页当作飞书日常入口。

源码候选新增 `seedance-novai`，仅对应核实过的 `https://xinghezhiyun.com` 企业版，独立凭据且 `auto_asset=false`；只读认证通过，真实生成闭环未验。`portable_catalog.py` 提供单 SKU 快照模块，尚未接入 `welcome` 的自动建表与事件分发。两项均不在 a41 固定包，不向旧安装器虚构可用命令。详细范围见 `docs/product/CUSTOMER_DEPLOYMENT_LESSONS.md`。

## 短剧三表候选

新建短剧工作区时在连接草稿首次 configure 加 `--workflow short-drama`，复用 plan/apply 和审核订阅流程。按 `docs/product/SETUP_FEISHU_USAGE.md` 绑定审核人并在执行主机准备三张审片图。费用授权与每次供应商提交单独核对。
