# T001 · DSH 插件技术验证报告（@deepseek-ai/dsh 0.2.2-rc.5）

> 任务：T001 DSH 插件技术验证（0.2.2-rc.5 实际版本）
> 执行 Agent：DSH Agent（dsh）
> 依据：先加载 skill `dsh-doc`，再按已安装版本的文档与源码逐项核实；**未修改 DSH 源码或安装目录**。
> 交付：本报告 + `dsh/demo-plugin/`（最小可运行 Host 插件）+ `dsh/mcp-bundle-example/`（配置型 MCP 客户端示例）+ `dsh/verify-demo.ps1`。

---

## 0. 证据分级图例

- **[动态验证]**：在本机实际执行命令并观察到输出（命令与真实输出见 §9）。
- **[静态阅读]**：阅读已安装版本的文档/源码/清单得出，未执行运行时验证。
- 路径约定：`<INSTALL>` = `D:\Program Files\deepseek-harness\resources\app.asar\dsh`（Desktop ASAR 安装根）；包路径相对 `<INSTALL>\node_modules\@deepseek-ai\...`。

---

## 1. 安装版本与环境事实

| 项 | 值 | 证据 |
|---|---|---|
| DSH CLI 包 | `@deepseek-ai/dsh` **0.2.2-rc.5** | `<INSTALL>\node_modules\@deepseek-ai\dsh\package.json`（name/version）[静态阅读] |
| Desktop runtime 包 | `@deepseek-ai/dsh-desktop-runtime` **0.2.2-rc.5** | `<INSTALL>\package.json:1-5,13` [静态阅读] |
| Cordis | `@deepseek-ai/cordis` **4.1.0** | `<INSTALL>\package.json:7` [静态阅读] |
| 运行 profile | `desktop`（`DSH_PROFILE=desktop`） | 环境变量输出 [动态验证] |
| Profile 目录 | `C:\Users\Administrator\.dsh\profiles\desktop` | `DSH_PROFILE_DIR` [动态验证] |
| Node | v24.15.0 | `node --version` [动态验证] |
| `dsh --version` | `0.2.2-rc.5` | CLI 实测 [动态验证] |

`@deepseek-ai/dsh-tools`、`@deepseek-ai/dsh-skill`、`@deepseek-ai/dsh-mcp-client` 等参与本验证的包，版本均为 `0.2.2-rc.5`（见各自 `package.json`）。`dsh-agent-preset`（含 `dsh-doc` skill 文档）同为 `0.2.2-rc.5`。

> 说明：`dsh --profile desktop --dump-config` 被 CLI 拒绝（“profile "desktop" is managed exclusively by the Electron application”），因此未通过 CLI 导出组合配置；插件机制结论改用已安装包的 `cordis.patch.yml`、源码与本地静态/动态检查佐证（见下）。

---

## 2. 插件目录结构（bundle 形态）

**结论**：可安装插件 = 一个普通 npm 包，其 `package.json` 声明 `dsh.bundle.patch` 指向本包的 `cordis.patch.yml`；该 YAML 用 Loader patch 语法 `insert` 若干插件行。可选提供 `locale/*.json`（标题/描述/详情）、`docs/DETAIL.md`、`icon.svg` 作为插件管理器展示资源。Host 入口文件（`index.js`）通过 `exports` 暴露。这不是 DSH 源码树内的目录，而是工作区内的独立包，安装后由 Loader 组合进 profile。

证据：
- `dsh-doc` 的 `references/host-plugin.md:7-27,29-56`（Manifest 最小示例、`dsh.bundle.patch`、display metadata/icon/files/exports）[静态阅读]
- 模板 `@deepseek-ai/dsh-agent-preset/skills/dsh-doc/templates/decoration/{package.json,cordis.patch.yml,index.js,client.js,locale/en.json,docs/DETAIL.md,icon.svg}` [静态阅读]
- 已安装的真实 bundle：`@deepseek-ai/dsh-base/package.json:34-38`（`dsh.bundle.patch`）、`@deepseek-ai/dsh-base/cordis.patch.yml:15-16`（`- insert:` 行）[静态阅读]
- Profile 侧记录：`C:\Users\Administrator\.dsh\profiles\desktop\package.json:10-21`（`dsh.profile.bundles` 列出启用的 bundle，含本地 `@local/ai-org-console` 以 `link:` 方式）[静态阅读]

本任务交付的 `dsh/demo-plugin/` 即按此结构构建（见 §8）。

---

## 3. 插件注册机制（如何把插件挂进 DSH）

**结论**（三层的组合）：

1. **Bundle 层**：包 `package.json` 的 `dsh.bundle.patch` 指向 `cordis.patch.yml`；patch 是 YAML 数组，顶层 `- insert: [ { id, name, config?, disabled?, ... } ]` 插入插件行。`id` 是稳定行标识，后续层按 `id` 覆盖/禁用；`name` 是可解析的包名（Loader 据此 import 插件模块）；`config` 是该行插件配置（整体替换，不 merge）；`!!js` 表达式可动态求值；`disabled` 可禁用行。
2. **Profile 层**：profile 的 `package.json` 用 `dsh.profile.bundles` 声明启用哪些 bundle；profile 的 `cordis.patch.yml` 是用户的覆盖层（最后写入者胜，按 `id` 覆盖 config / disabled，或 `insert` 新行）。
3. **插件模块层**：`index.js` 导出以下形态之一（不可混用）：
   - `export function apply(ctx, config) {}`，可附 `export const inject = [...]`（声明依赖的 Service）与 `export const Config`（配置 schema）；或
   - 一个 Service 类作为 default export。
   插件内的资源用 `ctx.effect(...)` 或 `ctx.on(...)` 注册并返回清理函数，随插件卸载自动释放。

启用/安装的官方入口：`plugin_manager` 工具的 `install_bundle`（安装包并选择 bundle）与 `set_plugin`/`set_bundle`（启停），或 Web 侧 **Plugins → Add plugin**；不要手写 profile 的 `package.json`/`cordis.patch.yml` 来安装（由 `install_bundle` 完成）。HMR 开启时配置变更即时生效；否则需重启。

证据：
- `host-plugin.md:58-65`（Host 导出形态、`inject`/`Config`/`ctx.effect`/`ctx.on`）[静态阅读]
- `@deepseek-ai/dsh-base/cordis.patch.yml:15-23`（真实 `insert` 行：`tool-plugin-manager`/`plugin-manager` 等，含 `disabled: !!js "!ctx.get('profileContext')"`）[静态阅读]
- `C:\Users\Administrator\.dsh\profiles\desktop\cordis.patch.yml:1-3,68-80`（用户覆盖层：按 `id` 覆盖 `ui-chat`/`ui-settings` 等 config）[静态阅读]
- `@deepseek-ai/dsh-plugin-manager/README.md`（`install_bundle`/`set_plugin`/`set_bundle`、HMR、profile 持久化）[静态阅读]
- `plugin-development.md:3-13,15-22`（用 `plugin_manager install_bundle`，勿手工改 profile；先交付可运行插件）[静态阅读]
- 真实插件导出示例：`@deepseek-ai/dsh-tool-todo/src/index.ts:22-23,118`（`export const name` / `export const inject = ['tools','sessionProjections']` / `export async function apply(ctx,config)`）[静态阅读]

---

## 4. 工具注册机制

**结论**：工具通过 `ctx.tools.register(definition, options?)` 注册到 `ctx.tools` 注册表（`@deepseek-ai/dsh-tools` 提供的 `ToolsService`）。推荐用 `defineTool({...})` 构造 `ToolDefinition`：

- `defineTool` 产出 `ToolDefinition`：`{ name, description, parameters(原始 JSON Schema), output: { schema(原始 JSON Schema), render(args,value)→ContentBlock[], presentationMeta? }, execute(args, ctx)→JSON, timeoutMs?, isConcurrencySafe?, presentCall?, presentResult?, finalizeContent?, projectContent? }`。
- `ctx.tools.register()` 会校验 `output { schema, render }` 与 `output.schema` 是否为受支持 JSON Schema，并返回精确的 disposer；同名全局注册冲突报错；`run_code` 名为 PTC 保留名。
- 注册后 schema 自动进入 system-prompt 组装（模型看到的工具名/描述/参数）。
- 策略链：`tools/pre-execute`（可 allow/deny/ask）→ `ctx.tools.guard()`（同步、单调拒绝）→ `tools/execute`（包裹 dispatch）→ `tools/post-execute`（检查/替换结果）→ `tools/result`（只读终态）。逐 agent 收敛用 `ctx.tools.restrict({allow,deny})`（仅能移除；需作用在 `agent.ctx`）。
- 执行器由 `@deepseek-ai/dsh-tool-executor-native`（默认）或 `@deepseek-ai/dsh-tool-executor-ptc` 提供；`dsh-base` 默认挂 native、PTC 行 `disabled: true`。
- MCP server 的工具由 `@deepseek-ai/dsh-mcp-client` 发现后以 `mcp__<serverName>__<tool>` 注册到同一 `ctx.tools`。

**关键点**：`ctx.tools.register()` 接受的是**任意合法 `ToolDefinition` 对象**，`defineTool` 只是官方构造器（负责把作者态 schema DSL 编译成原始 JSON Schema）。因此自包含的最小 Demo 可以直接给出等价的对象（见 §8/§9 已用真实 `@deepseek-ai/dsh-tools` 校验通过）。

证据：
- `@deepseek-ai/dsh-tools/README.md:32-62,86-92,137`（`defineTool` 用法、`ctx.tools.register`、条件工具、`restrict`/`guard`、MCP 注册）[静态阅读]
- `@deepseek-ai/dsh-tools/src/index.ts:128-153`（`register()` 实现：校验 `output.render`/`output.schema`，插入 scope 层，返回 disposer；`RUN_CODE_NAME` 保留）[静态阅读]
- `@deepseek-ai/dsh-tools/src/schema.ts:484-546,555-633`（`DefineToolOptions` 与 `defineTool` 生成的 `ToolDefinition` 结构）[静态阅读]
- `@deepseek-ai/dsh-tools/src/contracts.ts:27-103`（`ToolDefinition extends ToolSchema`，`output`/`execute` 契约）[静态阅读]
- 真实工具插件：`@deepseek-ai/dsh-tool-todo/src/index.ts:12,136-140`（`import { defineTool } from '@deepseek-ai/dsh-tools'`，`ctx.tools.register(defineTool({...}))`）；`@deepseek-ai/dsh-tool-todo/package.json:43-49`（`peerDependencies` 含 `@deepseek-ai/dsh-tools`）[静态阅读]
- `@deepseek-ai/dsh-base/cordis.patch.yml:516-524`（`tools` 行 + `tool-executor-native` 行；`tool-executor-ptc` `disabled: true`）[静态阅读]

---

## 5. Skill 加载方式

**结论**：Skill 是一套可复用的任务指令，通过 `ctx.skills` 注册表（`@deepseek-ai/dsh-skill`）合并多来源：

- **注册表**：`@deepseek-ai/dsh-skill` 提供 `ctx.skills`；provider 用 `ctx.skills.registerProvider(...)` 贡献目录，插件内嵌 skill 用 `ctx.skills.register(...)`（runtime provider）；注册表做合并、重名决议（近层优先，同层按 rank→注册顺序→provider 内顺序）、校验与按需加载（`get(name)` 每次读正文，不缓存正文）。
- **本地磁盘 provider**：`@deepseek-ai/dsh-skill-filesystem` 扫描 root，识别 `<root>/<name>/SKILL.md` 或 `<root>/<name>.md`（仅一层深，嵌套不发现）；SKILL.md 需 YAML frontmatter，含 `name`（kebab-case）与 `description`，可选 `whenToUse`/`metadata`/`disable-model-invocation`/`user-invocable`。默认 root 与优先级：`<projectRoot>/.dsh/skills`(100) → `<projectRoot>/.agents/skills`(200) → `Config.customSkillDirs`(300) → `<dshHome>/skills`(400) → `<agentsHome>/skills`(500)；`bundledSkillDir` 可加 rank 600。
- **模型侧消费**：`@deepseek-ai/dsh-tool-skill` 渲染会话目录（`<available_skills>` 摘要）并提供 `skill` 加载工具；用户可在输入中用 `/name` 显式触发（仅 user-invocable）；调用策略 `modelInvocable`/`userInvocable` 决定出现在模型目录/用户命令。

本会话即实际加载了 `dsh-doc` skill（base 目录 `...\dsh-agent-preset\skills\dsh-doc`，含 `SKILL.md` + `references/` 资源），即为“bundled/本地目录型 skill 被工具加载”的现成例子。

证据：
- `@deepseek-ai/dsh-skill/README.md:28-68,82-104`（`ctx.skills`、`registerProvider`/`register`、invocation policy）[静态阅读]
- `@deepseek-ai/dsh-skill-filesystem/README.md:34-42,44-56,58-77`（SKILL.md 格式、roots 优先级表、Config）[静态阅读]
- `@deepseek-ai/dsh-tool-skill/README.md:28-58,137-148`（会话目录模板、`skill` 工具、`/name` 显式触发）[静态阅读]
- 实例：`@deepseek-ai/dsh-agent-preset/skills/dsh-doc/SKILL.md:1-4`（frontmatter `name/description`）[静态阅读]
- `@deepseek-ai/dsh-base/cordis.patch.yml:312-319`（`skill` / `skill-filesystem` / `tool-skill` 三行默认挂载）[静态阅读]

---

## 6. MCP Client 接入方式

**结论**：通过 `@deepseek-ai/dsh-mcp-client` 插件（一条配置行 = 一个 server）。最简做法是**配置型 bundle**：`package.json` 声明 `dsh.bundle.patch`，patch 只 `insert` 一行 `@deepseek-ai/dsh-mcp-client`，无需 Host/Client 入口文件。

关键配置字段：`serverName`（命名空间，`[A-Za-z0-9_-]{1,32}`，同 scope 唯一）、`transport`（`stdio` 或 `streamable-http`）、`url`（http）/`headers`，或 `command`/`args`/`env`/`cwd`（stdio）、`failOnStartupError`、`toolCallTimeoutMs`(默认 60000)、`startupTimeoutMs`、`reconnect.*`、`expandTemplates`（支持 `${credential:REF}`）。

行为：连接成功后工具以 `mcp__<serverName>__<rawName>` 注册进 `ctx.tools`（与 Claude Code/Codex 同形）；发现失败保留上一代工具；`stdio` 子进程环境按 `/KEY|PASSWORD|SECRET|TOKEN/i` 与 `DSH_*` 清洗后合并显式 `env`；`failOnStartupError: true` 时首连失败拒绝激活。凭证建议用凭据服务引用而非写入会话明文。

证据：
- `@deepseek-ai/dsh-mcp-client/README.md:30-53,55-72`（最小配置、字段表、`mcp__<serverName>__<tool>`）[静态阅读]
- `dsh-doc` `references/mcp-bundle.md:1-5`（配置型 bundle + `templates/mcp`）[静态阅读]
- 模板 `@deepseek-ai/dsh-agent-preset/skills/dsh-doc/templates/mcp/{package.json,cordis.patch.yml}` [静态阅读]
- `@deepseek-ai/dsh-base/cordis.patch.yml:510-511`（`mcp-resources` 行默认挂载；MCP client 本身需显式配置）[静态阅读]

本任务交付 `dsh/mcp-bundle-example/` 作为该形态的模板（供 T002 复用，见 §8）。

---

## 7. 插件配置持久化方式

**结论**：

- **声明**：插件用 `export const Config`（Schemastery schema）声明配置；Loader 在激活时按行的 `config` 校验。调参放在 `Config`，用户通过 `cordis.patch.yml` 覆盖（用户 patch 层跨升级保留）。
- **静态持久化**：配置值落在 profile 的 `cordis.patch.yml` 对应 `id` 行的 `config`（用户层覆盖 bundle 默认；**整块替换、不 merge**）。默认值/初值在 bundle 的 `cordis.patch.yml` 行里。
- **运行时保存**：`apply()` 返回后若需保存自身配置，**不能**去读/改 profile 的 `cordis.patch.yml`，而是用 config editor：
  ```js
  const entry = ctx.fiber.entry
  const editor = ctx.get('configEditor')
  if (entry === undefined || editor === undefined) throw new Error('Configuration cannot be saved in this profile')
  await editor.edit(entry, current => ({ ...current, field: value }))
  ```
  editor 会保留其余行/注释/`!!js`、校验候选、与其他 profile 变更串行、拒绝被更高层覆盖的值；普通字段修改会重启插件，`.volatile()` 字段原地更新、用 `config.field.get()` 读取。
- **密钥**：token 等敏感值用 `ctx.credentials.modifyRecord()`（凭据服务）保存，**不要**写进 config；`inject` 中声明 `credentials` 或用 `ctx.get('credentials')`。
- 对应服务：`@deepseek-ai/dsh-config-editor`（`ctx.configEditor.edit()`）、`@deepseek-ai/dsh-credentials`（凭据记录）。

证据：
- `dsh-doc` `references/configuration.md:1-12`（config editor 用法、`.volatile()`、credentials）[静态阅读]
- `@deepseek-ai/dsh-config-editor/README.md:26-44,63-69`（挂载、`edit()` 原子写、保留注释/`!!js`、只编辑 profile 根 Include 的行）[静态阅读]
- `host-plugin.md:65-71`（`Config` 激活校验；调用 config editor 前先读 schema）[静态阅读]
- 真实配置行：`@deepseek-ai/dsh-base/cordis.patch.yml:447-450`（`tool-todo` 行 `config.allowParallelInProgress`）；`C:\Users\Administrator\.dsh\profiles\desktop\cordis.patch.yml:4-67`（`llm-pi-ai` 用户覆盖 config）[静态阅读]

---

## 8. 交付的最小可运行 Demo

### 8.1 `dsh/demo-plugin/`（Host 插件，注册 `demo_echo` 工具）

```
dsh/demo-plugin/
├─ package.json        # dsh.bundle.patch → cordis.patch.yml；exports "." → index.js
├─ cordis.patch.yml    # - insert: [ { id: dsh-demo-plugin, name: '@local/dsh-demo-plugin', config:{greeting:hello} } ]
├─ index.js            # export function apply(ctx, config) + ctx.effect(() => ctx.tools.register(demo_echo))
├─ locale/en.json      # meta.title/description/detail
├─ locale/zh.json
├─ docs/DETAIL.md
├─ icon.svg
├─ test-apply.mjs      # 本地 mock ctx 自检：注册 + execute + render
└─ README.md           # 安装与逐步验证说明
```

`index.js` 刻意做成**零外部 import**：`demo_echo` 的 `ToolDefinition` 直接以普通对象给出，其结构等价于 `defineTool()` 产物；因此本地 `link:` 安装时无需自带 `node_modules` 即可被 Loader 加载。正常发布版可改为 `import { defineTool } from '@deepseek-ai/dsh-tools'` 包裹同结构对象。详见 `index.js` 顶部注释。

### 8.2 `dsh/mcp-bundle-example/`（配置型 MCP 客户端模板，供 T002）

仅 `cordis.patch.yml` 插入 `@deepseek-ai/dsh-mcp-client`（`serverName: demo`, `transport: streamable-http`, `url: http://127.0.0.1:8000/mcp`, `failOnStartupError: true`），加 locale/docs/icon。用法与替换点见其 README。

### 8.3 逐步验证命令（本地、只读、不改 profile）

```powershell
# [1] 版本（动态）
dsh --version                                       # 期望 0.2.2-rc.5

# [2] 语法（动态）
cd E:\Project\crossborder-ai\dsh\demo-plugin
node --check index.js

# [3] 清单/本地化 JSON 解析（动态）
node -e "for (const f of process.argv.slice(1)) { JSON.parse(require('node:fs').readFileSync(f,'utf8')); console.log('OK '+f) }" `
  package.json locale\en.json locale\zh.json ..\mcp-bundle-example\package.json

# [4] apply() 自检（动态：mock ctx 注册并执行 demo_echo）
node test-apply.mjs

# [5] 用真实 @deepseek-ai/dsh-tools 校验 ToolDefinition（动态，需 DSH 环境变量）
#     见 §9.4 的 dts-validate.cjs 运行方式

# 一键：pwsh -File E:\Project\crossborder-ai\dsh\verify-demo.ps1
```

安装到 profile 并做端到端验证（**会改动 profile，需用户确认后执行**）：

1. Web：**Plugins → Add plugin → 选择 `E:\Project\crossborder-ai\dsh\demo-plugin`**；
   或用 `plugin_manager` 工具 `install_bundle`，`target = E:\Project\crossborder-ai\dsh\demo-plugin`。
2. 在 **Plugins** 确认出现“DSH demo plugin / DSH 演示插件”与图标、详情页。
3. 新会话让模型“调用 demo_echo，text=ping”，期望工具结果 `demo_echo: ping`。
4. 回滚：Plugins 中关闭/移除该 bundle（或移除 profile `cordis.patch.yml` 对应覆盖）。

---

## 9. 验证命令与实际输出（本机实测）

### 9.1 `dsh --version` [动态验证]
```
0.2.2-rc.5
```

### 9.2 `node --check` + 清单解析 + patch 结构检查 [动态验证]
```
node --check OK
OK ...\demo-plugin\package.json
OK ...\demo-plugin\locale\en.json
OK ...\demo-plugin\locale\zh.json
OK ...\mcp-bundle-example\package.json
OK ...\mcp-bundle-example\locale\en.json
OK ...\mcp-bundle-example\locale\zh.json
OK ...\demo-plugin\cordis.patch.yml
OK ...\mcp-bundle-example\cordis.patch.yml
```

### 9.3 `node test-apply.mjs`（mock ctx 自检）[动态验证]
```
PASS test-apply.mjs
  plugin        : dsh-demo-plugin
  inject        : ["tools"]
  registered    : demo_echo (output schema type=string)
  execute()     : demo_echo: pong
  render()      : [{"type":"text","text":"demo_echo: pong"}]
  activation log: [dsh-demo-plugin] activated; registered tool "demo_echo" (greeting=hi)
```

### 9.4 用真实 `@deepseek-ai/dsh-tools` 校验 ToolDefinition [动态验证]
运行方式（用 DSH 自带 Electron-as-Node 解析 ASAR 内的库）：
```
ELECTRON_RUN_AS_NODE=1 "<DSH_NODE_EXECUTABLE>" dsh\dts-validate.cjs dsh\demo-plugin\index.js
```
输出：
```
REAL-VALIDATION PASS
  tool name      : demo_echo
  output schema  : {"type":"string"}
  params schema  : {"type":"object","properties":{"text":{"type":"string","description":"Text to echo back."}},"required":["text"],"additionalProperties":false}
  projected keys : name,description,parameters
```
说明：`assertSupportedJsonSchema`、`projectToolSchema` 均为 `@deepseek-ai/dsh-tools@0.2.2-rc.5` 的**真实导出**，即 `ctx.tools.register()` 与 schema 投影使用的同一实现。

### 9.5 用真实 js-yaml 解析两份 `cordis.patch.yml` [动态验证]
运行 `dsh\parse-patch.cjs`（Electron-as-Node + 安装内 js-yaml）输出：
```
PARSED ...\demo-plugin\cordis.patch.yml
  entries=1 insertRows=1 -> [{"id":"dsh-demo-plugin","name":"@local/dsh-demo-plugin","config":{"greeting":"hello"}}]
PARSED ...\mcp-bundle-example\cordis.patch.yml
  entries=1 insertRows=1 -> [{"id":"dsh-demo-mcp","name":"@deepseek-ai/dsh-mcp-client","config":{"serverName":"demo","transport":"streamable-http","url":"http://127.0.0.1:8000/mcp","failOnStartupError":true}}]
```

### 9.6 未执行的检查
- **未把 demo 安装进 live profile**（避免改动共享 `desktop` profile，影响其他会话）；因此“Loader 实际激活、模型实际调用 `demo_echo`、插件管理器展示/图标渲染”为**未动态验证**。
- `dsh --profile desktop --dump-config` 被 CLI 拒绝（profile 由 Electron App 独占管理），未取得组合配置导出。

---

## 10. 逐项：动态验证 / 静态阅读 对照

| 验证项 | 结论来源 | 具体动态证据 |
|---|---|---|
| 安装版本 0.2.2-rc.5 / cordis 4.1.0 | 静态清单 + **动态** CLI | §9.1 `dsh --version` |
| 插件目录结构（bundle/patch/locale/docs/icon） | 静态（文档+真实包） + **动态** 解析 | §9.2/§9.5 解析 demo 清单与 patch |
| 插件注册机制（patch insert / apply / inject / Config / ctx.effect / profile bundles） | 静态（dsh-base patch、profile package.json、plugin-manager 文档） | 未在 live profile 装载（未动态验证激活） |
| 工具注册机制（`ctx.tools.register` / `defineTool` / ToolDefinition 结构 / schema 校验） | 静态源码 + **动态** 真库校验 | §9.3 mock 注册执行；§9.4 真库 `assertSupportedJsonSchema`/`projectToolSchema` |
| Skill 加载方式（registry/provider/SKILL.md/roots/consumer） | 静态（三个包 README + 实例 SKILL.md） | 本会话实际加载 `dsh-doc` skill（间接证据） |
| MCP Client 接入（dsh-mcp-client 配置/命名/传输） | 静态（README + 模板） | 未连接真实 server（T002 再做） |
| 插件配置持久化（Config/patch 覆盖/configEditor/credentials） | 静态（configuration.md、config-editor README、真实 patch 行） | 无运行时写配置测试 |

---

## 11. 未验证事项与技术风险

1. **未在 live profile 安装/激活 demo**：Loader 实际加载、HMR、插件管理器视觉（标题/图标/详情）、模型端到端调用 `demo_echo` 均未动态验证。建议由用户在一次可控会话中按 §8.3 安装验证后回滚。
2. **本地 `link:` bundle 的模块解析**：Demo 用零 import 规避了“linked 本地包无 node_modules 时无法解析 `@deepseek-ai/dsh-tools`”的坑；正式发布若 `import` DSH 包，需保证包依赖可解析（走 registry 安装或自带依赖）。已在本报告明确此设计取舍。
3. **`defineTool` 与手写等价对象的漂移风险**：若上游 `ToolDefinition` 结构变更，手写对象可能失配；已用真库 `assertSupportedJsonSchema`/`projectToolSchema` 校验当前版本通过，并建议正式版改用 `defineTool`。
4. **Skill / MCP 均只做静态核实**：MCP 真实连接、工具发现、认证与异常返回留待 T002。
5. **SHOPEE Token 边界**：本任务不涉及 Shopee Token；插件侧不得持有/暴露 Shopee Token（后续 MCP 设计需坚持 Token 留在 CrossBorder Cloud/后端，DSH Agent 不接触）。
6. **禁止编造**：本报告所有“动态”结论均附实际命令输出；未执行项已明确标注“未动态验证”。

---

## 12. 结论

- 已依据 `@deepseek-ai/dsh` **0.2.2-rc.5** 实际安装的文档与源码，逐项核实并文档化：插件目录结构、插件注册机制、工具注册机制、Skill 加载方式、MCP Client 接入方式、插件配置持久化方式。
- 交付了符合 `dsh-doc` 模板的最小 Host 插件 `dsh/demo-plugin/`（含 `package.json`/`cordis.patch.yml`/`index.js`/`locale`/`docs`/`icon`），其 `ToolDefinition` 已用**真实 `@deepseek-ai/dsh-tools@0.2.2-rc.5`** 的导出做 schema 校验与投影通过；并附逐步验证命令。
- 交付配置型 MCP 客户端模板 `dsh/mcp-bundle-example/`，供 T002 Remote MCP 复用。
- 全程未修改 DSH 源码或安装目录；未在 live profile 安装（避免影响共享环境），相关端到端激活列为“未动态验证”，供后续在受控会话中确认。
