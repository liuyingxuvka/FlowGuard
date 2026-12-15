# 只读普查前的合成核对清单

本清单仅根据脚本文本与程序实现推导预期，未执行。每组独立建例。只用下列虚构代码，禁止加载项目业务模块、测试或规则定义。

## 先核对统计单位

以项目内文件和图中的完整函数标识共同区分函数。标记数、绑定数、静态调用点数、函数数各有分母。一个函数可以同时有标记和绑定，也能有多类返回证据，合计只算一次。声明允许返回 undefined 是计划列明的静态证据，即使当前实现总返回数字，也要保留声明这一列。另列可达的直接返回、可自然结束、无法判断、同步记录限制。未能判断时不得宣称没有命中。

1. 在两个不同的合成文件中分别放置下面两段。交换文件处理顺序后仍应为两个函数，其中一个正例。原脚本以短名保存结果，会使顺序影响结论。

```ts
// flowguard: same REPLICA
export function price() { return undefined }
```

```ts
// flowguard: same REPLICA
export function price() { return 1 }
```

2. 两个函数再同被一条声明绑定。应看到两处绑定，但函数并集仍为两个。未绑定的测试辅助函数列入原始标记数，单独报告其排除情况。测试文件中只定义调用辅助函数的函数，最多证明存在一个静态调用点。
3. 下例的标记在多行模板字符串内。当前按文本寻找标记，再选后三行内首个函数的做法有误收风险。真实语法注释数应为零。若与产品索引不一致，记录差异，不能用它决定是否开发。

```ts
export const note = `
 // flowguard: same TEMPLATE
`
export function price() { return undefined }
```

4. 单独准备一个语法残缺的文件、一个缺失目标的标记和一个动态绑定名。把每个异常都放入整个普查流程，核对其各有明确原因，不得静默漏掉、覆盖明确正例或以断言退出。无完整结果时保留待核状态。

## 返回值反例

每例放到独立文件中，上一行写 `// flowguard: same SAMPLE`。另将其中一个普通函数复制到 `.tsx` 文件以检查语法选择。除明确写明的特殊情况外，例子均为普通同步函数。

| 合成声明 | 预期 |
| --- | --- |
| `export function f() {}` | 函数体可自然结束。 |
| `export function f(x: boolean) { const n = 1; if (x) { return n } }` | x 为假时自然结束。 |
| `export const f = (x: boolean) => x ? 1 : undefined` | x 为假时直接返回 undefined。 |
| `export function f() { return void 0 }` | 返回 undefined。 |
| `export function f(o?: {a: {b: number}}) { return o?.a.b }` | 省略参数时整条可选链返回 undefined。 |
| `export function f(o: {v?: number}) { return o.v }` | 空对象会得到 undefined。仅看可选链无法识别。 |
| `export function f(): number \| undefined { return 1 }` | 仅声明允许。不可声称存在已知输入使它返回 undefined。 |
| `export function f() { if (true) return 1 }` | 无可自然结束的分支。 |
| `export function f() { return 1; return undefined }` | 第二个返回不可达。 |
| `export function f() { try { return undefined } finally { return 1 } }` | 实际返回 1。 |
| `export function f() { try { return 1 } finally { return } }` | 最终裸返回覆盖原值。 |
| `export function f() { const undefined = 1; return undefined }` | 该名称被局部常量遮蔽。 |
| `export function f() { return ({n: 1})?.n }` | 已知非空对象，返回数字。 |
| `export function f() { return {n: undefined} }` | 外层结果是对象。 |
| `export function f() { throw new Error() }` | 仅抛出异常。 |
| `export async function f() { return undefined }` | 同步得到 Promise，单列异步限制。 |
| `export function* f() { return undefined }` | 同步得到迭代器，单列生成器限制。 |
| `export function f(g: () => unknown) { return g() }` | 需查明外部返回约束，不能从该文本判断。 |

无法证明复杂分支时允许报告待核。合成阴性不能被当成触发开发的充分证据。检查覆盖应包括原脚本的裸返回、null、带缺省值、嵌套函数和仅对象字段类型含 undefined 的对照。

## 输出与隔离

- 使用与被审查版本一致的源码根配置和纳入范围。按规则标记、规则绑定、交集和去重后的并集核对函数数，另列被排除的测试辅助函数和解析或绑定问题。规则指向的文字说明不构成可执行绑定。
- 只在临时空间保存图和随附缓存，输入应由只读边界保护。不可直接在真实目录套用递归读取全部文件的合成快照函数。使用批准范围内的文件清单，拒绝越界链接。只交付汇总，不输出函数名、路径、输入、源码或原始异常。
- 若以后实现返回值比较，独立区分顶层 undefined、null、结果缺失、异常和规则未给出结论。同步记录与隔离重放两边应有一致结果。保留非支持输入和嵌套非 JSON 值的现有限制。
