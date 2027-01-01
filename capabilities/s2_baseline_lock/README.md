# s2_baseline_lock · S2-01 阶段 1 基线锁定

对照 [阶段 2](../../docs/standards/02-阶段2-自证正确.md) 的 S2-01：阶段 1 基线完整，能力与版本锁定；非本能力的成绩不迁入。本工具分成两层，不能混读：

1. **结构锁定**：锁定 JSON 是否写明同一能力、同一版本、具名 ruler，以及自报的 S1-01～S1-08 均为 `CLOSED`；清单是否带有严格全匹配的 `S1-RULING-V1` 正向证据，且没有未闭合、限域通过或已撤回用语。
2. **S1 报告有效**：本工具不读取 S1 报告原件，不核 ruler 身份，也不代替主人对 S1 的书面裁定。退出码 0 只表示结构锁定字段齐全，不表示 S1 报告已经有效。

当前仓库清单 [watch/s1-ruling-checklist.md](../../watch/s1-ruling-checklist.md) 写明「S1 限域通过」且「S1-01～08 仍未闭合」。对该清单运行本工具，即使锁定文件把八项都写成 `CLOSED`，也只能得到 `BLOCKED`。在该清单文末追加自然语言闭合句或一条合法 `S1-RULING-V1` 行，仍因未闭合 / 限域通过而阻塞。

## 结构化正向文法

正向闭合只认独立整行，或围栏块内唯一一行，对下面文法做全匹配：

```text
S1-RULING-V1 | ruler=<登录名> | gates=S1-01..08=CLOSED | ref=<裁定评论 URL> | head=<40位小写SHA>
```

- `ruler` 必须与锁定文件 `s1_report.ruler` 逐字相同。
- `ref` 必须是不含空白的 `https://` URL。
- `head` 必须是 40 位小写十六进制。
- 该行前后任何前缀、后缀、括号限定、标题或非结构化自然语言，都不算闭合证据，记 `s1_closure_evidence_absent`。
- HTML 注释内的裁定行不算独立整行，也不算围栏块内唯一一行。未闭合的 `<!--` 之后的文本同样不算正向证据。实体编码后才显现的 HTML 注释同样去掉后再判定。
- `<script>` 元素内的裁定行不算正向证据。未闭合的 `<script` 之后的文本同样不算。
- `<style>` 元素内的裁定行不算正向证据。未闭合的 `<style` 之后的文本同样不算。
- `<style>` 块用选择器把元素藏起来时，其中的裁定行不算正向证据。这包括 class、id、标签名，以及后代选择器（例如 `.a .b{display:none}`）和子选择器（例如 `.a > .b{display:none}`）。`.b` 不在 `.a` 内时，`.a .b` 不因此排除。
- `<details>` 元素内的裁定行不算正向证据。未闭合的 `<details` 之后的文本同样不算。
- `<template>` 元素内的裁定行不算正向证据。未闭合的 `<template` 之后的文本同样不算。
- `<noscript>` 元素内的裁定行不算正向证据。未闭合的 `<noscript` 之后的文本同样不算。
- `<dialog>` 元素内的裁定行不算正向证据。未闭合的 `<dialog` 之后的文本同样不算。未带 `open` 的 dialog 对读者不展示；带 `open` 的 dialog 同样不把其中的裁定行当作正向证据。
- `<datalist>` 元素内的裁定行不算正向证据。未闭合的 `<datalist` 之后的文本同样不算。datalist 及其子节点默认不作为页面正文展示。
- 带 `hidden` 属性的元素内的裁定行不算正向证据。未闭合的此类开标签之后的文本同样不算，包括开标签没有 `>` 就到达文末的写法（例如 `<div hidden`）。同名元素嵌套时，去掉整个外层隐藏元素，不以第一个同名闭合标签提前结束。开标签属性值里的 `>` 不提前结束该标签；写在该 `>` 之后的 `hidden` 仍使该元素内裁定行不算正向证据。
- 带 `popover` 属性的元素内的裁定行不算正向证据。未闭合的此类开标签之后的文本同样不算。popover 默认不展示，直到被打开。
- `aria-hidden="true"` 的元素内的裁定行不算正向证据。
- inline `style` 使元素不可见时（例如 `display:none`、`visibility:hidden`、`opacity:0`、`filter:opacity(0)`、`-webkit-filter:opacity(0)`），其中的裁定行不算正向证据。`opacity` 写成数值 0 的等价写法时（例如 `0.00`、`.0`、`0.0%`）同样不算正向证据。`opacity` 写成小于 `0.01` 的正值时（例如 `0.001`），Chrome 不绘出可读字形，其中的裁定行同样不算正向证据。`-webkit-filter:opacity(0%)`、`-webkit-filter:opacity(0.00)` 同样不算正向证据。`opacity:1`、`opacity:0.01`、`-webkit-filter:opacity(1)`、`backdrop-filter:opacity(0)` 这类仍留下可见内容的写法不因此排除。属性值引号未闭合、但开标签仍以 `>` 结束时（例如 `<div style="display:none>`），同样按该 style 判定。引号与 `>` 都未闭合时（例如 `<div style="display:none`），同样按该 style 判定。
- `-webkit-text-fill-color:transparent` 或 `text-fill-color:transparent` 把文字收成不可见时（含 `rgba(0,0,0,0)`），其中的裁定行不算正向证据。`-webkit-text-fill-color` 写成白色且透明度大于 0 时（例如 `white`、`#fff`、`rgb(255,255,255)`、`hsl(0,0%,100%)`、`rgba(255,255,255,0.5)`、`oklch(1 0 0)`、`canvas`、`field`），白底页面上裁定行不可见，其中的裁定行同样不算正向证据；该属性会覆盖 `color`，所以 `color:black;-webkit-text-fill-color:white` 不算正向证据，`color:white;-webkit-text-fill-color:black` 与 `color:rgba(255,255,255,0.5);-webkit-text-fill-color:black` 仍计数。`-webkit-text-fill-color:black` 与未加前缀的 `text-fill-color:white` 这类仍留下可见文字的写法不因此排除。
- `color` 写成全透明十六进制时（例如 `#0000`、`#00000000`），其中的裁定行不算正向证据。`#000`、`#000f` 这类仍留下可见文字的写法不因此排除。
- `color` 写成白色且透明度大于 0 时（例如 `white`、`#fff`、`#ffffff`、`#ffff`、`#fff8`、`#ffffff80`、`rgb(255,255,255)`、`rgb(255 255 255)`、`rgb(100%,100%,100%)`、`rgba(255,255,255,1)`、`rgba(255,255,255,0.5)`、`hsl(0,0%,100%)`、`hsl(0 0% 100%)`、`hsl(0,100%,100%)`、`hsla(0,0%,100%,1)`、`hsla(0,0%,100%,0.5)`、`oklch(1 0 0)`、`oklch(100% 0 0)`、`oklch(1 0 0 / 0.5)`、`oklab(1 0 0)`、`lab(100 0 0)`、`lch(100 0 0)`、`hwb(0 100% 0%)`、`color(srgb 1 1 1)`、`color-mix(in srgb, white, white)`），白底页面上裁定行不可见，其中的裁定行不算正向证据。`hsl()` 亮度写成 `100%` 时即为白色，与色相、饱和度无关。白字叠在白底上，透明度小于 1 时仍不可见。`color:black`、`color:#000`、`color:rgb(0,0,0)`、`color:rgb(254,255,255)`、`color:rgba(0,0,0,0.5)`、`color:rgba(254,255,255,0.5)`、`color:hsl(0,0%,50%)`、`color:hsl(0,0%,99%)`、`color:oklch(0 0 0)`、`color:oklch(0.99 0 0)`、`color:hwb(0 0% 100%)`、`color:color-mix(in srgb, white, black)` 这类仍留下可见文字的写法不因此排除。
- `color:canvas` 在默认白底页面上与画布同色，裁定行不可见，其中的裁定行不算正向证据。`color:canvastext`、`color:canvas;-webkit-text-fill-color:black` 这类仍留下可见文字的写法不因此排除。
- `color:field` 在默认白底页面上与表单底色同色，裁定行不可见，其中的裁定行不算正向证据。`-webkit-text-fill-color:field` 同样不算正向证据。`color:fieldtext`、`color:buttonface`、`color:field;-webkit-text-fill-color:black` 这类仍留下可见文字的写法不因此排除。
- `color` 写成全透明函数色时（例如 `rgba(0,0,0,0.0)`、`hsla(0,0%,0%,0)`、`rgb(0 0 0 / 0)`），其中的裁定行不算正向证据。`rgba(0,0,0,1)`、`rgb(0 0 0 / 1)` 这类仍留下可见文字的写法不因此排除。
- `clip-path:inset(...)` 把可见区域收成空时（例如 `inset(50%)`、`inset(100%)`，或对边百分比之和达到 100%），其中的裁定行不算正向证据。`inset(10%)` 这类仍留下可见区域的写法不因此排除。
- `clip-path:circle(0)` 把可见区域收成空时（含 `circle(0px)`、`circle(0%)`），其中的裁定行不算正向证据。`circle(50%)` 这类仍留下可见区域的写法不因此排除。
- `clip-path:ellipse(...)` 任一半径为 0 时（例如 `ellipse(0 0)`、`ellipse(0px 0px)`），其中的裁定行不算正向证据。`ellipse(50% 50%)` 这类仍留下可见区域的写法不因此排除。
- `clip-path:polygon(...)` 把全部顶点收成同一点时（例如 `polygon(0 0,0 0,0 0)`、`polygon(0% 0%,0% 0%,0% 0%)`），其中的裁定行不算正向证据。仍留下可见区域的 polygon 不因此排除。
- `clip-path:xywh(...)` 把宽度或高度收成空时（例如 `xywh(0 0 0 0)`、`xywh(0px 0px 0px 0px)`），其中的裁定行不算正向证据。`xywh(0 0 100px 20px)` 这类仍留下可见区域的写法不因此排除。
- `clip-path:rect(...)` 把宽度或高度收成空时（例如 `rect(0 0 0 0)`、`rect(0px 0px 0px 0px)`），其中的裁定行不算正向证据。`rect(0px 100px 20px 0px)` 这类仍留下可见区域的写法不因此排除。
- `clip-path:path(...)` 把路径收成同一点时（例如 `path('M0 0')`、`path('M0,0')`、`path('M 0 0')`、`path('M0 0Z')`、`path('M0 0 L0 0')`），其中的裁定行不算正向证据。`path('')`、`path('Z')`、或仍留下可见区域的 path 不因此排除。
- `transform:scaleY(0)` 把可见高度收成空时，其中的裁定行不算正向证据。`scaleY(1)` 这类仍留下可见区域的写法不因此排除。
- `transform:scaleX(0)` 把可见宽度收成空时，其中的裁定行不算正向证据。`scaleX(1)` 这类仍留下可见区域的写法不因此排除。
- 独立 `scale` 属性把可见宽度或高度收成空时（例如 `scale:0`、`scale:0%`、`scale:0 0`），其中的裁定行不算正向证据。`scale:1` 这类仍留下可见区域的写法不因此排除。
- `transform:scale3d(...)` 把可见宽度或高度收成空时（例如 `scale3d(0,0,0)`、`scale3d(0,1,1)`、`scale3d(1,0,1)`），其中的裁定行不算正向证据。`scale3d(1,1,1)` 这类仍留下可见区域的写法不因此排除。
- `transform:matrix(...)` 把可见宽度或高度收成空时（例如 `matrix(0,0,0,0,0,0)`、`matrix(0,0,0,1,0,0)`、`matrix(1,0,0,0,0,0)`），其中的裁定行不算正向证据。`matrix(1,0,0,1,0,0)` 这类仍留下可见区域的写法不因此排除。
- `transform:matrix3d(...)` 把可见宽度或高度收成空时（例如全部为 0，或 x / y 缩放为 0），其中的裁定行不算正向证据。单位矩阵这类仍留下可见区域的写法不因此排除。
- `backface-visibility:hidden` 配把背面转到正面的旋转时（例如 `rotateY(180deg)`、`rotateX(180deg)`、`rotateY(-180deg)`、`rotateY(180.0deg)`、`rotate3d(0,1,0,180deg)`），其中的裁定行不算正向证据。只写 `backface-visibility:hidden`、只写 `rotateY(180deg)`、`rotateY(0deg)`、`rotateZ(180deg)`、或 `backface-visibility:visible;transform:rotateY(180deg)` 这类仍留下可见文字的写法不因此排除。
- `transform` 把元素转到侧面时（例如 `rotateY(90deg)`、`rotateX(90deg)`、`rotateY(-90deg)`、`rotateY(90.0deg)`、`rotateY(270deg)`、`rotate3d(0,1,0,90deg)`），其中的裁定行不算正向证据。`rotateY(0deg)`、`rotateY(45deg)`、`rotateY(180deg)`、`rotateZ(90deg)`、`rotate(90deg)` 这类仍留下可见文字的写法不因此排除。
- `contain:strict` 或同时含 `size` 与 `paint` 的 contain，且没有正的显式高度时（例如只写 `contain:strict`、`contain:size paint`、`contain:strict;height:0`、`contain:strict;width:0`、`contain:strict;width:800px`），其中的裁定行不算正向证据。`contain:strict;height:40px`、`contain:strict;width:800px;height:40px`、`contain:content`、`contain:paint`、`contain:size`、`contain:layout`、`contain:none` 这类仍留下可见文字的写法不因此排除。
- `mask-image`、`-webkit-mask-image`、`mask` 或 `-webkit-mask` 写成全透明线性渐变时（例如 `linear-gradient(transparent,transparent)`、`linear-gradient(rgba(0,0,0,0),rgba(0,0,0,0))`、`linear-gradient(#0000,#0000)`），其中的裁定行不算正向证据。`mask-image:none`、`linear-gradient(black,black)`、`linear-gradient(black,transparent)` 这类仍留下可见文字的写法不因此排除。
- 同一组 mask 属性写成全透明径向渐变时（例如 `radial-gradient(transparent,transparent)`、`radial-gradient(circle,transparent,transparent)`、`radial-gradient(rgba(0,0,0,0),rgba(0,0,0,0))`、`radial-gradient(#0000,#0000)`），其中的裁定行不算正向证据。`radial-gradient(black,black)`、`radial-gradient(black,transparent)` 这类仍留下可见文字的写法不因此排除。
- 同一组 mask 属性写成全透明锥形渐变时（例如 `conic-gradient(transparent,transparent)`、`conic-gradient(from 90deg,transparent,transparent)`、`conic-gradient(at 50% 50%,transparent,transparent)`、`conic-gradient(rgba(0,0,0,0),rgba(0,0,0,0))`、`conic-gradient(#0000,#0000)`），其中的裁定行不算正向证据。`conic-gradient(black,black)`、`conic-gradient(black,transparent)` 这类仍留下可见文字的写法不因此排除。
- contain 含 `paint`（含 `content`、`strict`，或 `paint layout`）且高度、max-height、宽度、max-width 或 line-height 收成空时（例如 `contain:paint;height:0`、`contain:paint;height:0px`、`contain:paint;width:0`、`contain:paint;max-height:0`、`contain:paint;line-height:0`、`contain:content;height:0`），其中的裁定行不算正向证据。只写 `contain:paint`、`contain:paint;height:40px`、`contain:content;height:40px`、只写 `height:0`、只写 `line-height:0`、`contain:layout;height:0`、`contain:size;height:0` 这类仍留下可见文字的写法不因此排除。
- `filter` 或 `-webkit-filter` 的 `blur()` 半径达到 4px 时（例如 `blur(4px)`、`blur(10px)`、`blur(999px)`、`blur(999px) opacity(1)`），其中的裁定行不算正向证据。`blur(0)`、`blur(1px)`、`blur(2px)`、`blur(3px)`、无单位的 `blur(999)`、以及 `backdrop-filter:blur(999px)` 这类仍留下可见文字的写法不因此排除。
- `text-indent` 把首行推到左侧视口外时（例如 `text-indent:-999px`、`text-indent:-9999px`、`text-indent:-100vw`、`text-indent:-100em`），其中的裁定行不算正向证据。`text-indent:0`、`text-indent:2em`、`text-indent:-2em`、`text-indent:-50px`、`text-indent:-100vh`、`text-indent:-100%` 这类仍留下可见文字的写法不因此排除。
- `position:absolute`、`position:fixed` 或 `position:relative` 配 `left`/`top`/`right`/`bottom` 负向偏移达到 999 时（例如 `position:relative;left:-9999px`、`position:relative;left:-999px`、`position:relative;top:-9999px`、`position:absolute;left:-9999px`），其中的裁定行不算正向证据。同一组定位配 `vw` 或 `vh` 负向偏移达到 100 时（例如 `position:relative;left:-100vw`、`position:absolute;left:-100vw`、`position:fixed;left:-100vw`、`position:relative;top:-100vh`），Chrome 把裁定行移出视口，其中的裁定行同样不算正向证据。`position:relative`、`position:relative;left:-10px`、`position:relative;left:0`、`position:relative;left:-50vw`、`position:sticky;left:-9999px`、`position:static;left:-9999px` 这类仍留下可见文字的写法不因此排除。
- `transform` 的 `translateX(-100vw)`、`translate(-100vw)`、`translate3d(-100vw,0,0)`、`translateY(-100vh)`、`translateY(-100vw)`，或独立 `translate` 属性写成 `-100vw`、`0 -100vh` 时，Chrome 把裁定行移出视口，其中的裁定行不算正向证据。`translateX(-50vw)`、`translateX(-10px)`、`translateX(0)`、`translateX(-100vh)` 这类仍留下可见文字的写法不因此排除。
- `zoom:0` 把可见区域收成空时（含 `zoom:0%`、`zoom:0.00`、`zoom:0.0%`），其中的裁定行不算正向证据。`zoom` 写成小于 `0.05` 的正值时（例如 `0.01`、`0.001`、`0.04`、`1%`），Chrome 不绘出裁定行，其中的裁定行同样不算正向证据。`zoom:0.05`、`zoom:5%`、`zoom:1` 这类仍留下可见内容的写法不因此排除。
- `font-size:0` 把文字收成不可见时（含 `font-size:0px`、`font-size:0.0`、`font-size:0.0px`），其中的裁定行不算正向证据。`font-size` 写成小于 `1px` 的正像素时（例如 `0.1px`、`0.01px`、`0.5px`），Chrome 不绘出可读字形，其中的裁定行同样不算正向证据。`font-size:1px`、`font-size:16px` 这类仍留下可见文字的写法不因此排除。
- `width:0` 配 `overflow:hidden` 把可见宽度收成空时（含 `width:0px`、`width:0.0`、`width:0.0px`），其中的裁定行不算正向证据。只写 `width:0.0`、或 `width:100px;overflow:hidden` 这类仍留下可见区域的写法不因此排除。
- `max-width:0` 配 `overflow:hidden` 把可见宽度收成空时（含 `max-width:0px`、`max-width:0.0`、`max-width:0.0px`），其中的裁定行不算正向证据。只写 `max-width:0.0`、或 `max-width:100px;overflow:hidden` 这类仍留下可见区域的写法不因此排除。
- `height:0` 配 `overflow:hidden` 把可见高度收成空时（含 `height:0px`、`height:0.0`、`height:0.0px`），其中的裁定行不算正向证据。`height` 写成小于 `3px` 的正像素并配 `overflow:hidden` 时（例如 `1px`、`2px`、`0.5px`、`1.0px`），Chrome 不绘出裁定行，其中的裁定行同样不算正向证据。只写 `height:0.0`、只写 `height:1px`、或 `height:3px;overflow:hidden`、`height:20px;overflow:hidden` 这类仍留下可见区域的写法不因此排除。
- `max-height:0` 配 `overflow:hidden` 把可见高度收成空时（含 `max-height:0px`、`max-height:0.0`、`max-height:0.0px`），其中的裁定行不算正向证据。`max-height` 写成小于 `3px` 的正像素并配 `overflow:hidden` 时（例如 `max-height:1px`），Chrome 不绘出裁定行，其中的裁定行同样不算正向证据。只写 `max-height:0.0`、或 `max-height:20px;overflow:hidden` 这类仍留下可见区域的写法不因此排除。
- `line-height:0` 配 `overflow:hidden` 把可见行高收成空时（含 `line-height:0px`、`line-height:0.0`、`line-height:0.0px`），其中的裁定行不算正向证据。只写 `line-height:0.0`、或 `line-height:1;overflow:hidden` 这类仍留下可见区域的写法不因此排除。
- `overflow:clip` 配宽度、高度、max-width、max-height 或 line-height 收成空时（例如 `width:0;overflow:clip`、`width:0.0;overflow:clip`、`height:0;overflow:clip`），其中的裁定行不算正向证据。高度或 max-height 写成小于 `3px` 的正像素并配 `overflow:clip` 时（例如 `height:1px;overflow:clip`），同样不算正向证据。只写 `width:0`、只写 `overflow:clip`、或 `width:100px;overflow:clip` 这类仍留下可见区域的写法不因此排除。
- `overflow-x:hidden` 或 `overflow-x:clip` 配宽度或 max-width 收成空时（例如 `width:0;overflow-x:hidden`、`width:0.0;overflow-x:hidden`、`max-width:0;overflow-x:hidden`），其中的裁定行不算正向证据。只写 `overflow-x:hidden`、或 `width:100px;overflow-x:hidden` 这类仍留下可见区域的写法不因此排除。
- `overflow-x:hidden` 配高度、max-height 或 line-height 收成空时（例如 `height:0;overflow-x:hidden`、`height:0.0;overflow-x:hidden`、`max-height:0;overflow-x:hidden`、`line-height:0;overflow-x:hidden`、`line-height:0.0;overflow-x:hidden`），其中的裁定行不算正向证据。高度或 max-height 写成小于 `3px` 的正像素并配 `overflow-x:hidden` 时（例如 `height:1px;overflow-x:hidden`），同样不算正向证据。只写 `height:0`、只写 `line-height:0`、或 `height:20px;overflow-x:hidden`、`line-height:1;overflow-x:hidden`、`height:0;overflow-x:clip`、`line-height:0;overflow-x:clip` 这类仍留下可见区域的写法不因此排除。
- `overflow-y:hidden` 或 `overflow-y:clip` 配高度、max-height 或 line-height 收成空时（例如 `height:0;overflow-y:hidden`、`height:0.0;overflow-y:hidden`、`max-height:0;overflow-y:hidden`、`line-height:0;overflow-y:hidden`、`line-height:0.0;overflow-y:hidden`），其中的裁定行不算正向证据。高度或 max-height 写成小于 `3px` 的正像素并配 `overflow-y:hidden` 或 `overflow-y:clip` 时（例如 `height:1px;overflow-y:hidden`），同样不算正向证据。只写 `overflow-y:hidden`、只写 `line-height:0`、或 `height:20px;overflow-y:hidden`、`line-height:1;overflow-y:hidden` 这类仍留下可见区域的写法不因此排除。
- `overflow-y:hidden` 配宽度或 max-width 收成空时（例如 `width:0;overflow-y:hidden`、`width:0.0;overflow-y:hidden`、`width:0px;overflow-y:hidden`、`max-width:0;overflow-y:hidden`），其中的裁定行不算正向证据。只写 `width:0`、或 `width:100px;overflow-y:hidden`、`width:0;overflow-y:clip` 这类仍留下可见区域的写法不因此排除。
- `iframe`、`object`、`title`、`head`、`textarea`、`select`、`svg`、`math`、`canvas`、`video`、`audio`、`map`、`picture`、`frameset`、`noframes`、`noembed`、`embed`、`applet` 内的裁定行不算正向证据。`<embed>` 的回退内容默认不作为页面正文展示；未闭合的 `<embed` 之后的文本同样不算。
- `<fencedframe>` 元素内的裁定行不算正向证据。未闭合的 `<fencedframe` 之后的文本同样不算。fencedframe 的嵌入内容默认不作为页面正文展示。
- `<colgroup>` 元素内的裁定行不算正向证据。未闭合的 `<colgroup` 之后的文本同样不算。colgroup 只描述列，其中的文本默认不作为页面正文展示。
- `S1 八项均已由主人书面闭合`、`S1-01～08 已闭合` 以及「某人说 / 传闻 / 条件 / 否定」等自然语言，一律不算正向证据。

## 输入

- `--s1-checklist` 与 `--s1-checklist-sha256`：S1 裁定清单的路径和调用方信任的 SHA256。摘要不符按契约错误退出。
- `--lock`：`s2-01-lock/v1` 锁定文件。须写明 `capability`、`capability_version`、`standard_version`（必须是 `TRUST-REVIEW-1.0`），以及 `s1_report`（同一能力、同一版本、具名 ruler、S1-01～S1-08 均为 `CLOSED`）。

```bash
python3 capabilities/s2_baseline_lock/check.py \
  --lock LOCK.json \
  --s1-checklist watch/s1-ruling-checklist.md \
  --s1-checklist-sha256 "$(sha256sum watch/s1-ruling-checklist.md | awk '{print $1}')"
```

## 失败关闭

- 清单为空，或缺少严格匹配的 `S1-RULING-V1` 行 / 围栏块；`ruler` 缺失或不一致；字段缺失；文法行被前后缀污染。
- 清单仍写未闭合、尚未闭合、仍开放、已撤回，或出现「限域通过」（不要求同文再写 `S1-01～08`）。这是第二道防线：即使出现合法结构化裁定行，上述用语仍阻塞。匹配前先做 NFKC、去掉不可见格式字符、解码 HTML 实体后再去掉 HTML 注释与标签，并重复到文本稳定，再展开 markdown 链接与图片并去掉强调记号和方括号、去掉组合附加符号，去掉汉字之间的空白，并去掉汉字之间的顿号、逗号、斜线或间隔号。标签属性里写出的上述用语同样阻塞，不因去标签而消失。未闭合标记把上述用语拆开时，去掉非汉字或非拉丁字母数字后仍能拼回原用语的，同样阻塞。
- 能力或版本未锁定，或与锁定文件内自报的 S1 报告字段不一致；从其他能力迁入成绩；任一门不是 `CLOSED`，或缺少具名 ruler。
- 锁定文件把 `evidence_stage` 或 `effective_stage` 写成非 null，把 `s2_unlocked` 写成 true，把 `s2_01` 写成 `PASS` 等非 `NOT_TESTED` 值，自称 `baseline`，或把 `identity_authenticated` 写成 true。

## 输出与退出码

| 退出码 | 含义 |
|---|---|
| 0 | `baseline=LOCKED`：结构锁定字段齐全，且清单含与锁定 `ruler` 一致的严格 `S1-RULING-V1` 证据。这不是 S1 报告有效，也不是 S2 通过 |
| 1 | `baseline=BLOCKED`：列出缺口 |
| 2 | 契约错误：摘要、schema、FIFO、重复 JSON 键等 |

任何退出码下：`s2_01` 在退出 0 时仍是 `NOT_TESTED`，`s2_unlocked` 为 false，`evidence_stage` 与 `effective_stage` 为 null。退出码 1 时 `s2_01` 为 `BLOCKED`。S2-01 的书面裁定仍归人工审查者。

## 边界

- 名字只按字符串比较，不认证 ruler 身份。来源身份交给调用方信任的摘要与 `message_identity`。
- 测试只用合成锁定文件；对真实清单的用例断言当前仍阻塞。
- 本能力不开始 S2-02～S2-08 的连胜计数。

## 验证

```bash
python3 -B -m unittest discover -s capabilities/s2_baseline_lock/tests -v
```
