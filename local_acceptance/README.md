# 本地验收程序（不是 X / Outlook 客户端）

`main.py demo` 通过 DrissionPage 启动真实 Chrome，用独立临时档案打开本地 HTTP 合成页面，不请求 X 或微软站点。页面统一标识为 `LOCAL FIXTURE - NOT X OR OUTLOOK`。登录、TOTP、邮箱验证和关注均为合成状态，不读取任何真实密码或令牌。`audit` 可按原方案校验账号文件，输出只含统计、行号和错误码。

前提：Python 3.12、`requirements.txt` 中的 DrissionPage 4.1.1.4 和可启动的 Chrome；默认 `chrome` 通道。此目录内运行：

- `python -B main.py demo`：完整合成会话。`--scenario unknown` 返回 3（等待人工核对），`--scenario interrupt` 返回 4（动作待核对）。
- `python -B main.py audit ../accounts.txt`：结构检查；有拒绝行时返回 2，不把账号交给浏览器。
- `python -B main.py simulate ../accounts.txt --start-date 2026-12-10 --days 15`：使用文件中的每个有效账号生成15天、无等待的行为验证；输出仅含账号哈希、日期、时段、动作计数和策略分钟范围。
- `python -B main.py live ../accounts.txt`：真实浏览会话按阶段目标持续浏览；day 1–7、day 15+ 为 10–15 分钟，day 8–14 为 5–10 分钟。每次完成会在 SQLite 的 `browse_session` 表记录目标秒数、实际秒数和状态，只有达到目标才登记 `browse_slot`。
- `python -B main.py live ../accounts.txt --browse-seconds 20`：仅用于本地短时验收，覆盖阶段目标；省略该参数时始终使用策略目标。
- `python -B -m unittest -v test_acceptance`：阶段、脱敏、正常浏览、挑战暂停、浏览器异常、档案恢复和关注核对。
- `powershell -NoProfile -File .\verify.ps1`：重跑并写出 `verification-record.txt`。

阶段分钟数同时是实际浏览的计时契约；正常 `live` 会话会持续到目标秒数，测试通过注入时钟或 `--browse-seconds` 避免等待真实分钟。临时浏览器档案由程序释放，重启测试在同一个测试目录中重新启动浏览器并打开 SQLite。未实现或验收：真实 X/Outlook 页面绑定与跳转、账号密钥库、真实登录和任务、生产级任务租约与服务常驻、Windows 服务及 Linux systemd 部署、真实站点网络出口。没有将合成界面视作线上验收结果。

### 第三方交付格式检查

`audit` 仅分类 `----` / `|` 交付记录。三个已声明的形状报告 `DELIVERY_SHAPE_ONLY`；与当前七段文件的脱敏结构相符时报告 `DELIVERY_7_OBSERVED` / `DELIVERY_LAYOUT_UNCONFIRMED`。后者不是已确认格式：尤其不能从两个十六进制样式字段判断哪个是哪种令牌。交付记录不会计入可接受的引用配置，不输出原值，不连接真实站点。

### 三连字符交付格式

`<账号>---<密码>---<邮箱>---<AUTH_TOKEN>---<登录令牌>---<二次验证项>` 由 `audit` 单独识别。`DELIVERY_STRUCTURE_VALID_NOT_IMPORTED` 表示六个位置通过结构校验，但明文交付行未导入运行配置。默认审计仍将其计入 `rejected`，退出码为 2。使用 `python -B main.py audit --structure-only ../accounts.txt` 时，结构有效且不重复的六段行计入 `accepted` 并出现在 `delivery_records`；全部通过时退出码为 0。该模式不导入、不提交、不验证任何凭据。报告只含行号、格式、字段数、错误码和验证码外形标签。`BASE32_LIKE` 不是一次性验证码；外形不能证明它是有效 TOTP 密钥。两个令牌位置只按说明命名，不根据外形推断用途、交换或提交。原有冒号格式和四连字符诊断保持不变。

本地登录门禁：合成表单仅向浏览器拦截的测试地址 POST。--scenario invalid-form、login-rejected 和 login-unavailable 分别模拟缺少字段、401 和 503，退出码分别为 5、6、7。失败状态写入 SQLite，不启动浏览。恢复测试使用同一测试目录重新运行；不会自动无限重试。


### 真实浏览器入口

`python -B main.py live ../accounts.txt` 使用六段 `---` 账号记录、账号独立持久化档案访问 X 正常网页。X 入口始终先打开 `https://x.com/`，再通过页面内登录控件的鼠标移动与点击进入登录流程；首页、探索页等栏目同样只通过页面元素点击，不直接输入栏目 URL。系统/环境代理只有设置 `X_AUTO_USE_SYSTEM_PROXY=1` 时才自动使用，也可通过 `--proxy` 显式指定。流程只在页面表单中输入账号、密码和验证信息；遇到账号确认页时按页面文案选择用户名或邮箱。需要 TOTP 时在独立标签页打开 `2fa.fun`，提交第六字段并读取六位验证码。登录成功后保存 SQLite 会话状态，打开首页和探索页并滚动，最终状态为 `AUTOMATIC_BROWSING`。

`python -B main.py live ../accounts.txt --all` 按文件顺序逐账号运行，不并发；每个账号使用独立档案和 SQLite 状态，账号之间默认间隔 30 秒，可用 `--inter-account-delay` 调整。若任一账号出现登录限流、可见安全挑战或仍处于登录冷却，程序写入六小时批次门禁并停止后续登录；剩余账号标为 `BATCH_DEFERRED`，重启后门禁未过期则全部返回 `BATCH_COOLDOWN`，不启动浏览器。单账号入口同样遵守已持久化的批次门禁。汇总仅输出账号哈希、状态、轨迹、脱敏诊断和计数，不输出原始账号或凭据。

多账号汇总区分 `automatic_browsing`、`cooldown`、`batch_cooldown`、`deferred`、`not_due` 和真正的 `failed`；批次门禁、延后、单账号冷却或本周未到调度时间不误报为任务失败。

程序不注入 stealth 指纹、不修改 `navigator`、不拦截或伪造风控请求，也不绕过 CAPTCHA/Arkose/Cloudflare。检测到可见安全验证、Arkose 路由、验证码 iframe、异常活动提示或登录限流时，立即停止该账号并写入冷却状态；使用原生 Chrome/Chromium、独立档案、顺序执行和页面可见等待来降低误报与重复提交，而不是规避检测。

live 入口在登录确认后写入 `first_success` / `last_login`，随后按照 `scheduler.py` 计算账号阶段计划；首次成功或跨周时启动浏览，同一周已经完成浏览时返回 `BROWSE_NOT_DUE`，不会重复提交登录。浏览成功写入 `last_browse`，页面/任务异常分别保存为 `BROWSER_ERROR` 或 `BROWSE_ERROR`，重启后由 SQLite 状态和独立档案恢复判断。

登录限制、密码错误、账号确认失败、2FA 失败和浏览器故障分别保存为稳定错误码。Jetfuel 登录页会先等待访客上下文；密码字段可用时在同一表单填写用户名和密码后提交，密码字段带 `inert` 时严格按页面启用顺序分别提交，不重复提交同一阶段。`LOGIN_THROTTLED` 设置六小时单账号及批次冷却，冷却期内不会再次提交凭据。运行结果只含账号哈希、状态、状态轨迹、Cookie 名称/布尔状态以及登录端点的方法、状态码和路径等脱敏诊断，不输出原始字段、Cookie 值、查询参数或请求体。第四、第五字段仅完成格式映射，不注入 Cookie，也不用于后台接口。
