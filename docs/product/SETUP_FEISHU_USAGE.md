# Setup 后的飞书接入向导

交互安装与接入可使用 [统一终端向导 setup-run](SETUP_RUN_USAGE.md)。以下独立命令继续保留用于分阶段操作。

推荐统一入口 `setup-run`：私有终端隐藏输入密钥，飞书官方地址完成本人授权，再回终端核对建表计划。以下 `configure/connect` 是分阶段兼容入口，会开启短时本机页面；只有明确采用旧流程时才使用。接入向导沿用已安装的租户、项目、SKU 和分阶段审核人。

从 a25 起，`base_mode=create` 询问用途、位置及提交人，授权确认后自动创建、核验并保存实际 ID；`bind` 仍询问已有表及四个文本字段 ID。详见 [新建 Base](BASE_CREATION.md)。Setup 离线草稿不表示 Base 已创建。浏览器设备授权的 token 仅留在内存；下面的用户 token 文件方式是已有 token 操作者的备用路径，不是首次安装必需步骤。

## 兼容入口：临时本机页面

完成 `configure` 后，管理员可直接开启授权向导，无需手动获取用户 access token：

```sh
vfctl setup-feishu connect --root /srv/private/runtime \
  --session /srv/private/customer.feishu.json --token-file /srv/private/admin.token \
  --project YOUR_PROJECT --app-id cli_YOUR_APP \
  --app-secret-file /srv/private/feishu-app-secret --port 8791 --seconds 360
```

容器安装将 `--root` 换成 `--stack-root /srv/video-factory`，三个输入文件使用 `/work/...` 路径，对应 stack 的 `data/worker/`。文件需归容器用户 10001 所有且权限 0600；挂载仍为只读。管理员 token 与应用 secret 必须由客户自己保存在私有文件，不能放入 Git、命令参数或 Setup JSON。这些是分阶段内部命令；统一操作优先使用 setup-run，由向导处理管理员登录和应用秘密输入。

终端返回带一次性片段的私有链接；仅启动者可见，不分享或截图该链接。远程服务器通过同端口 SSH 隧道打开，例如 `ssh -N -L 8791:127.0.0.1:8791 user@customer-host`；浏览器访问终端给出的 127.0.0.1 链接。链接只可解锁一个浏览器会话，页面立即移除地址片段；关页、退出或过期后可重新运行命令。容器就绪日志也包含短时链接，仅服务器/Docker 管理员可读，精确临时容器退出后删除。窗口最长 360 秒，a18 在确认保存后自动关闭并返回终端；不是常驻公网管理页面。

页面顺序：欢迎 → 客户飞书应用设备授权 → 读取指定 Base 字段 → 展示租户、Base、表、字段、提交人、分阶段审核人和计划摘要 → 确认保存。取消不保存；最终提交再次验证管理员、当前飞书用户和字段。租户错误、原 Setup 与安装配置不符、草稿中途改动、管理员过期/撤销或计划变化均阻断。飞书用户 token 仅在窗口内存；保存或退出清除，不写入数据库、浏览器存储或配置文件。官方应用必须具备设备授权能力和 `bitable:app:readonly`、`contact:user.base:readonly` 权限；每个客户的应用和租户策略仍须实际验证。

保存绑定不会自动启动员工网页或付费任务。旧版 `review-ui / stack-review` 属于兼容入口，不在默认安装路径；旧 `plan/apply` 路径保留，供已有私有用户 token 的运维使用。

以下云端检查使用模拟授权服务：首次绑定、取消/确认、计划变化与权限拒绝、SQLite/PostgreSQL、实际 Chrome 桌面/窄屏、安装包及真实容器窗口清理。是否通过以 a17 当前提交的 Actions 为准；不能等同真实租户授权或真人验收。

## 终端与 Agent

原生部署示例（路径为示意，应换成客户自己的绝对路径）：

```sh
vfctl setup-feishu configure \
  --setup-session /srv/private/customer.setup.json \
  --session /srv/private/customer.feishu.json --interactive
```

每个答案保存后可以退出续填。终端导入成员可输入逗号分隔的 open_id。Agent 使用同一命令的 `--json`，遵守返回的 `next_question.input_schema`，以 `--answers /绝对路径/answers.json --expect-revision 当前版本` 提交答案；也支持 `--answers -` 从 stdin 读取。成员答案必须是 JSON 数组，不能填姓名或文件路径。重复字段映射、未知字段、无效 ID 和过期 revision 会被拒绝。

`open_id` 属于当前飞书应用的身份空间。若 Setup 中的审核人 ID 来自另一应用，在首次本人授权后先对比计划中的 `verified_operator.open_id` 与 `submitters`、`script_reviewers`、`video_reviewers`。预计由本人操作却不一致时，取消计划，以 `setup-feishu configure --answers ... --expect-revision ...` 在连接草稿中修正 `submitters`，并可填写 `script_reviewer`、`video_reviewer` 为当前应用返回的 `ou_...`；重新运行同一 `setup-run` 后再确认。修正只影响尚未绑定的项目连接，不改原 Base 记录。不要把另一应用的 open_id 当成已验证的成员。

```json
{"submitters":["ou_真实员工open_id"]}
```

以上是形状说明，不是真实可用 ID。连接草稿只存原 Setup 和非秘密答案，没有用户 token 或“已验证”的本地标记。原 Setup 改变后须重新创建连接草稿；服务端还会比对已安装项目，不接受伪造本地配置。

## 验证、保存和回读

```sh
vfctl setup-feishu plan --root /srv/private/runtime \
  --session /srv/private/customer.feishu.json \
  --token-file /srv/private/admin.token \
  --user-token-file /srv/private/operator.token
```

`plan` 校验产品管理员、已导入的完整 Setup、当前飞书用户租户以及字段实际结构，返回绑定目标、操作用户、字段名称、分阶段成员和 `plan_sha256`。此时没有保存飞书绑定。审核人列表是管理员指定的权限，只有审核人自己操作时才能验证其真实身份；此步骤不表示所有员工都已经登录。

核对上述对象后，使用相同参数运行 `apply --expect-plan 返回的摘要`。它再次读取身份和字段并核对计划；计划改变则拒绝，不会沿用过期授权。已绑定项目的租户/Base/表/字段不能静默切换，必须创建新项目。

`status` 使用相同 root、session、管理员 token；不需要飞书 token，也不连接飞书。它只报告账本中的绑定是否与草稿一致、是否需要恢复后重新核对，不能证明远端 token 仍有效。提交中断时先查 status，再重新 plan。

## 容器部署

在部署的 `data/worker` 私有目录内，以该目录的运行账户 UID/GID 10001 执行 configure 并保存 connection session；原 Setup 文件也需以 600 权限提供给该账户。不要把管理员 root 所有的 session 直接当成容器账户文件。向导的目录/文件检查要求当前账户所有、不可被其他账户写入；多进程保存有文件锁与 revision 检查。

在 Docker 主机上执行下列命令时，session 与 token 参数使用容器内 `/work` 路径，映射到该部署的 `data/worker`：

```sh
vfctl setup-feishu plan --stack-root /srv/video-factory \
  --session /work/customer.feishu.json \
  --token-file /work/admin.token --user-token-file /work/operator.token

vfctl setup-feishu status --stack-root /srv/video-factory \
  --session /work/customer.feishu.json --token-file /work/admin.token
```

apply 同样需要 `--expect-plan`。plan/apply 使用现有的一次性容器和短时飞书 HTTPS 中继；status 不启动出站中继。路径越界、旧部署格式、非健康服务会拒绝。原始凭据仅从客户私有文件读取；这些文件会被完整加密备份包含，应按有效期清理。

plan/apply/status 只读一个完整的草稿快照，不在只读挂载内创建锁或修改 session。configure 使用锁和原子替换保存。操作开始后修改的草稿供下一次命令读取；计划摘要绑定本次读取的具体快照，服务端另在事务内核对实际配置与权限。

## 员工权限与后续任务

Setup 指定的脚本审核人只可审核脚本，视频审核人只可审核视频；同一人担任两者时可处理两阶段。撤销权限后，历史事件重放也拒绝。旧手工 binding 若仅包含 `reviewers`，仍按其原来的“两个阶段均可审核”含义运行；没有自动扩大或改写旧权限。a15 的分阶段 binding 在不支持该结构的旧客户端中会拒绝，应使用同版本 CLI，不能将旧版作为降级后的可用业务客户端。

连接成功后，使用 [飞书任务手册](FEISHU_BRIDGE.md) 的 `prepare-import/import`、`prepare-review/review` 演练任务。连接本身不创建任务、不写飞书、不提交模型，也不代表员工已看过视频。恢复/升级会暂停旧绑定；管理员重新检查名单、plan/apply 后才恢复。

当前云端测试使用模拟飞书 HTTP、真实 SQLite/PostgreSQL 和独立 CLI 进程；真实飞书接入有历史实测；不同人员权限、非作者客户验收与完整业务仍须单独验证。

## 短剧三表候选

建新 Base 的 Setup 完成后，用 `vfctl setup-feishu configure --workflow short-drama --session CONNECTION --setup-session SETUP` 选择短剧流程。继续原有的 configure 问答、plan 和指定计划摘要的 apply。测试和正式模式都创建空的品牌与 SKU 资产表、演员与声卡库表、短剧生产任务表。重开同一连接草稿沿用已选流程。管理员按现有 feishu-review 流程启用专用应用订阅，再由提交人在任务表填任务编号、SKU 编号与剧本摘要。

每条任务的六关共用一条记录。员工在表内选择通过或退回修改，退回时需填审核意见。前四关使用脚本审核人，后两关使用视频审核人。系统回读原行，用事件操作者的 open_id、当前关卡、版本与指纹核验后回写。修订剧本会重开第一关。替换本关审片材料会重开本关。请等当前版本写回后再审下一步。写入结果不明确时先查目标行和主机日志中的回执状态。

执行主机管理员使用 `vfctl short-drama-feishu record-evidence --root STATE --admin-token-file TOKEN --project PROJECT --record RECORD --stage STAGE --revision N --action ACTION`。第三关核对比例图后选择 `lock-scale`。第五关独立记录 `authorize_billing --quoted-cny AMOUNT` 和试拍验收 `approve_pilot`。第六关实审三张体检图和档案后，用 `verify-bundle --bundle-sha256 DIGEST` 记录该版 HTML 摘要。审核消费者的供应商提交次数始终为零。

### 执行主机审片

在执行主机安装 Pillow，并把 ffmpeg 放入 PATH。用 `vfctl short-drama-review audit-master --manifest REVIEW.json --sequence SEQUENCE.json --fps 24 --master FINAL.mp4 --before-grade BEFORE.mp4 --out-dir NEW_DIR` 一次生成三张 JPEG、8 MiB 以内的自包含 HTML 及回执。调色前后母版须共享时间轴。只有最终母版时省略 --before-grade，并在每个 grade_samples 条目指定同场景标杆 reference_frame；此时图上明确标注 Reference。sequence 的切点与 plan-cuts 共用逐帧算法。为每个场景指定中性灰取样区，为每个商品露出（含最终包装）指定色块区，归一化坐标顺序为左、上、右、下。例如：

```json
{"sequence":[{"master_start_frame":0,"frames":24},{"master_start_frame":24,"frames":24}],
 "grade_samples":[{"frame":12,"roi":[0.1,0.2,0.2,0.3]}],
 "sku_samples":[{"frame":36,"roi":[0.4,0.4,0.5,0.5]}]}
```

### 配乐

先用 `vfctl short-drama-feishu plan-bgm --request REQUEST.json` 审预算、时长、情绪转折、纯器乐要求和权利声明。官方适配器配置为 `provider_profile=elevenlabs_music`，运营人需核对所用账户的商用授权。`render-bgm --request REQUEST.json --out-dir JOB --approve-plan HASH --key-file KEY` 使用相同的 short-drama-feishu 命令前缀，按确认摘要单次提交。固定 JOB 保存提交意图和结果；响应不明时保留 JOB 供人工对账。同一计划的已完成结果可复用。人工配乐选择 `mode=user_override_bgm` 并提供 `override_audio_path`，直接执行 render-bgm，费用为零。供应商请求字段见 [官方 Compose music API](https://elevenlabs.io/docs/api-reference/music/compose)。
