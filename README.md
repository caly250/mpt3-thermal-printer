# MPT-III 便携热敏打印机 · 完整方案

> 机型：**MPT-III**（厦门普瑞特 PRT / HPRT，80mm 便携热敏）
> 本机地址：`00:00:00:00:00:00` · 广播名 `MPT-III`

**一句话**：任何软件都能像用普通打印机一样打印，宽度锁定 80mm、长度自适应，转换质量无损最优，且**打印前可预览**。

---

## 🖱 不想敲代码？双击桌面图标就行

已创建 4 个桌面快捷方式（开始菜单里也有）：

| 图标 | 用途 |
|---|---|
| **MPT-III 打印编辑器** | ★ 打开图形编辑器：输入内容 → 实时预览 → 点「打印」 |
| **MPT-III 打印服务(弹预览)** | ★ 推荐：接住打印任务后**自动弹窗预览**（像佳能那样） |
| MPT-III 打印服务(只预览) | 后台接任务，只生成预览图，绝不出纸 |
| MPT-III 打印服务(自动出纸) | 后台接任务并打印（每次先确认） |

**日常用法**（★ 实测通过，已设开机自启）：
1. ~~双击「MPT-III 打印服务(弹预览)」~~ **已设为开机自启，无需手动启动**
2. 任何软件（Word/记事本/浏览器）打印时选 `MPT-III Thermal`
3. **编辑器自动弹出**并载入内容，右边就是预览
4. 满意了点「🖨 打印」，不满意就关掉 —— **不出纸**

> ⚠ 桥接服务没在跑的话，打印**不会**弹窗（任务会留在 spool 里，下次启动桥接时补处理）。

**开机自启**（已配置，注册表 Run 键，用户级无需管理员）：

```powershell
python autostart.py install     # 安装（已执行）
python autostart.py status      # 查看状态
python autostart.py run         # 立即启动
python autostart.py uninstall   # 移除
```

- 自启用 `pythonw`（无窗口）静默运行，日志在 `bridge_nogui.log`
- 无控制台时「每次确认」模式自动跳过（不会卡住），弹窗预览不受影响

**PDF 智能适配**（外部软件打印的关键优化）：
- 别的软件按 A4(210mm) 排版，直接压到 80mm 纸会让字缩成 1/3
- 编辑器载入 PDF 时会**自动裁掉页面白边**，再按内容宽度等比缩放
- 实测：同一份文档，内容显示长度从 39mm → **49mm**（字大了 25%）
- 顶部工具栏可关闭：「载入 PDF 时自动裁白边」勾选框

---

## 一、核心结论

| 问题 | 答案 |
|---|---|
| Windows 为什么"连上了但不是打印机"？ | BLE 私有 GATT 服务，Windows 没有通用驱动 |
| 需要官方软件吗？ | **不需要**，Python 直接发 ESC/POS |
| 需要换 C/Rust 等低级语言吗？ | **不需要**，实测瓶颈是 BLE 握手（1~7s）不是计算 |
| 为什么之前连不上？ | Windows 配对后**僵尸连接**，解除配对即解决 |
| 纸宽/纸长？ | 宽**固定 80mm**（576点），长**自适应**（连续纸卷） |

---

## 二、三层架构（全部实测通过）

```
┌──────────────┐  打印   ┌─────────────────────┐
│ Word / 记事本 │ ─────> │ MPT-III Thermal      │  ← 出现在"设备和打印机"
│ 浏览器 / 看图 │        │ (虚拟打印机)          │
└──────────────┘        └──────────┬──────────┘
                                   │ 文件端口直写（零弹窗）
                                   v
                         ┌─────────────────────┐
                         │ spool/job.pdf        │  ← 自动落盘
                         └──────────┬──────────┘
                                   │ 桥接服务监视
                                   v
                         ┌─────────────────────┐
                         │ 203DPI 栅格化        │
                         │ 576点 + 抖动 + 锐化   │
                         │ ★ 生成打印预览 ★      │
                         └──────────┬──────────┘
                                   │ BLE 常驻连接
                                   v
                              ┌─────────┐
                              │ MPT-III │
                              └─────────┘
```

---

## 三、关键技术数据

### GATT 服务

```
服务 e7810a71-73ae-499d-8c15-faa9aef0c3f2   ← 打印机私有
      bef8d6c9-9c21-4c9e-b632-bd58c1009f9f  (write,notify,read)  ★ 主写特征
服务 000018f0  打印机服务
      00002af1 (write) / 00002af0 (notify)
服务 49535343-...  串口透传
服务 0000180a  设备信息
```

### 链路是双向的（实测回传）

| 查询 | 返回 | 含义 |
|---|---|---|
| DLE EOT 1~4 | `0x12` | 在线 / 有纸 / 无错误 |
| ESC v | `0x00` | 正常 |

### 性能实测

**传输吞吐**（20KB 载荷，不耗纸）

| chunk | 带响应 | 无响应 |
|---:|---:|---:|
| 20 | 0.6 KB/s | 10.2 KB/s |
| 100 | 2.8 KB/s | 47.2 KB/s |
| **512** | 12.1 KB/s | **217.8 KB/s** |

**端到端**

| 环节 | 耗时 |
|---|---|
| BLE 建立连接 | **0.96 ~ 7.18 s** ← 真正瓶颈 |
| 传输 57KB 位图 | 0.23 s |
| 传输 542B 小票 | 0.006 s |
| 机芯走纸 100mm | 1.3 ~ 2 s（物理限制） |

> **连接开销是传输的 1000 倍** → 优化方向是复用连接，不是换语言。
> 守护进程把单次打印从 ~5s 降到 **~10ms**。

---

## 四、快速上手

### 环境（已就绪）

```
Python 3.10.11  python.exe
pyserial · Pillow · numpy · bleak · qrcode · PyMuPDF · watchdog
```

### 步骤 1：解除 Windows 配对（必须，一次性）

```powershell
python mpt3.py unpair
```

> Windows 配对后会占住 BLE 连接（僵尸连接：显示已连接但 GATT 为空）。
> 这类 BLE 打印机**本就不需要系统配对**。可逆：`python mpt3.py pair`。

### 步骤 2：安装虚拟打印机（无需管理员）

```powershell
python mpt3bridge.py install
```

安装后 `MPT-III Thermal` 出现在「设置 > 蓝牙和其他设备 > 打印机和扫描仪」，
**任何软件**（Word / 记事本 / 浏览器 / 看图）都能选它打印。

### 步骤 3：启动桥接（先预览！）

```powershell
# 终端 1：打印守护进程（常驻连接，让打印快 1000 倍）
python mpt3d.py serve

# 终端 2：桥接服务 —— 预览模式（不出纸）
python mpt3bridge.py watch
```

然后随便找份文档打印到 `MPT-III Thermal`，桥接会：
1. 自动栅格化 → 576 点宽
2. 生成**打印预览图**（含刻度尺、出纸模拟）
3. 归档原文件
4. **不出纸**

### 步骤 4：确认满意后真打印

```powershell
# 最省纸：每次打印前暂停等回车
python mpt3bridge.py watch --live --confirm

# 或直接放行
python mpt3bridge.py watch --live
```

---

## 五、打印编辑器（图形界面，不用敲代码）

启动：双击桌面「**MPT-III 打印编辑器**」，或 `pythonw mpt3editor.py`

```
┌─────────────────────────────────────────────────────────────┐
│ 模板:[购物小票▼] 打开文本… 保存文本… 插入图片… 标记语法帮助  │
├──────────────────────────┬──────────────────────────────────┤
│  编辑区                  │  打印预览  长度 112mm · 897 行    │
│                          │  ┌────────────────────────────┐  │
│  # 喵喵便利店            │  │      喵喵便利店            │  │
│  ## MIAO MIAO STORE      │  │   MIAO MIAO STORE          │  │
│  ================        │  │ ══════════════════         │  │
│  [C]单号: {ORDER_NO}     │  │    单号: 20261015...       │  │
│  [R][B]合计: 57.40       │  │               合计: 57.40  │  │
│  {QR:ORDER:123}          │  │      ▓▓▓▓▓▓▓▓              │  │
│                          │  └────────────────────────────┘  │
├──────────────────────────┴──────────────────────────────────┤
│ 打印参数                                                     │
│ 字号 9.0 对齐 左/中/右 加粗 行距 1.32 走纸 3 切纸            │
│ 抖动算法 [floyd▼] 亮度 1.0 对比 1.0 伽马 1.0 锐化 0.6 自动色阶│
│ 浓度微调 加热点 7 时间 80 间隔 2                             │
│        [仅转换(不出纸)] [导出图片…] [刷新预览] [🖨 打印]     │
├─────────────────────────────────────────────────────────────┤
│ 预览已更新 · 纸张 80mm · 打印宽 576 点 · 长度 116mm · floyd  │
└─────────────────────────────────────────────────────────────┘
```

### ★ 从 AI 网页复制内容：自动清洗（四层管道）

AI（ChatGPT / Claude / Gemini / Google Docs）复制出来的文字有**四个坑**，
本编辑器在 `Ctrl+V` 瞬间自动全部处理：

| 坑 | 现象 | 解法 |
|---|---|---|
| **纯文本没有换行符** | 478 字连成一整行 | 读剪贴板 **HTML 格式**，用 `<p>/<li>` 还原段落 |
| **LaTeX 数学记号** | `$\rightarrow$` `x^{2}` `\frac{a}{b}` | 转 Unicode：`→` `x²` `a/b` |
| **Markdown 记号** | `**粗体**` `###` `\|表格\|` | 转热敏排版（加粗去壳/标题/纯文本表） |
| **隐形字符** | `\u2028` `\u00a0` `\u200b` `Tab` | 统一归一化 |

**处理链**：

```
剪贴板 HTML 格式
    ↓  cliphtml.py      解析 <p>/<li>/<table>，还原段落
Markdown 风格文本
    ↓  mathtext.py      LaTeX → Unicode（30 项转换，全部测试通过）
纯文本
    ↓  textdoc.normalize_text()   换行符/空格归一化
    ↓  textdoc.clean_markdown()   Markdown → 热敏排版
热敏纸可打印文本
```

**实测效果**（478 字一整坨 → 正常段落）：

```
清洗前：第 6 题｜微生物学先驱定位郭霍（Koch）：提出病原学说，确立郭霍四法则，创用固体培养基与染色技术…
清洗后：· 第 6 题｜微生物学先驱定位
        · 郭霍（Koch）：提出病原学说，确立郭霍四法则。
        · 巴斯德（Pasteur）：巴氏消毒法、狂犬病疫苗。
        · 题眼：能在无生命培养基中繁殖 → 必选支原体
        · 浓度 25°C，效率 ≥ 90%，α + β 关系
        · 公式 E = mc²，面积 S = 1/2 ab，√3 倍
```

**LaTeX 支持范围**（`mathtext.py`）：

| 类别 | 示例 |
|---|---|
| 箭头 | `→ ← ⇒ ⇐ ↔ ⇔ ↦ ↑ ↓` |
| 希腊字母 | `α β γ δ ε θ λ μ π σ φ ω` + 大写 |
| 上下标 | `x^{2}`→`x²`、`H_{2}O`→`H₂O` |
| 分数/根号 | `\frac{a}{b}`→`a/b`、`\sqrt{3}`→`√3`、`\sqrt[3]{8}`→`∛8` |
| 运算符 | `× ÷ ± ≤ ≥ ≠ ≈ ∞ ∈ ∪ ∩ ⊂ ∴ ∵ ∀ ∃` |
| 角度 | `^{\circ}`→`°`、`\%`→`%` |
| 微积分 | `\sum`→`Σ`、`\int`→`∫`（带上下标 `Σᵢ₌₀ⁿ`） |

> **安全设计**：没有 LaTeX 特征时原样返回，不会误伤正常文本；
> 未知命令原样保留，所以 `C:\demo\x` 这类路径不会被吃掉。

**手动重洗**：工具栏「**清洗排版**」按钮 —— 已粘贴的内容排版乱了就点它。

### 标记语法速查

| 写法 | 效果 |
|---|---|
| `# 大标题` | 居中 + 2倍大 + 加粗 |
| `## 副标题` | 居中 + 1.45倍 + 加粗 |
| `---` / `===` | 细线 / 双线分隔 |
| `[C]文字` | 本行居中 |
| `[L]` / `[R]` | 左对齐 / 右对齐 |
| `[B]` / `[U]` | 加粗 / 下划线 |
| `[S2]文字` | 2 倍大（S3 = 3倍…） |
| `[BR]` | 空一行 |
| `{QR:内容}` | 二维码（居中，自动定尺寸） |
| `{BAR:ABC123}` | 条形码 CODE128 |
| `{IMG:C:/a.png}` | 插入图片（按纸宽自适应） |
| `{FEED:3}` | 走纸 3 行 |
| `{CUT}` | 切纸 |

**可叠加**：`[R][B]合计: 57.40`

### 内置模板

购物小票 · 价格标签 · 二维码 · 条形码 · 地址标签 · 报表 · 空白

---

## 六、打印预览模式（★ 省纸核心）

三种预览方式，从省事到省纸：

| 方式 | 说明 | 出纸 |
|---|---|---|
| **编辑器实时预览** | 打字时右边同步更新（热敏模拟） | 不出 |
| **桥接自动弹窗** | 外部软件打印 → 自动弹编辑器 | 不出 |
| **预览图文件** | 生成 PNG 对比图（原图/抖动/模拟） | 不出 |

预览图包含：
- **80mm 纸卷真实比例**（含左右留白）
- **打印长度标注**（mm）
- **毫米刻度尺**
- **三联对比**：原图 → 抖动后 → 热敏模拟（实际出纸效果）

```powershell
# 命令行预览（不想开界面时）
python imgpipe.py preview photo.jpg -o preview.png --paper 80mm --dither floyd
python imgpipe.py preview doc.pdf -o p.png --no-source      # 只看效果
python imgpipe.py preview small.png -o p.png --zoom 2       # 放大看细节

# 转换但不打印
python mpt3bridge.py convert doc.pdf -o job.bin
```

---

## 七、图像质量调优

### 抖动算法选择

| 算法 | 适用场景 |
|---|---|
| **floyd** | 照片 / 通用（默认，细节最丰富） |
| **atkinson** | 高光更干净，复古风 |
| **stucki** | 比 FS 更锐利，边缘清楚 |
| **sierra** | 轻量，接近 FS |
| **bayer** | **文字 / 表格 / 线条图**（无随机噪点） |
| **threshold** | 纯黑白图形（边缘最锐利） |

### 质量参数

```powershell
--auto-level          自动色阶（拉满动态范围，推荐）
--sharpen 1.0         USM 锐化（文字更清晰）
--gamma 1.2           提亮
--contrast 1.2        增强对比
--brightness 1.1      提亮
--threshold 128       二值化阈值
--paper 80mm          纸张规格
--max-rows 8000       长度上限保护（0=不限）
```

### 图像处理流水线（`imgpipe.py`）

1. **高质量缩放** LANCZOS + EXIF 方向修正
2. **色调映射** 自动色阶 / 伽马 / 亮度 / 对比度
3. **锐化** USM 反锐化掩模
4. **抖动** 7 种算法
5. **热敏模拟** 点扩散 + 纸纹噪点（预览用）
6. **分带传输** 256 行/带，防缓冲溢出
7. **浓度控制** `ESC 7` 加热参数

### 纸张规格

| 规格 | 纸宽 | 可打印 | 点数 |
|---|---|---|---|
| **80mm**（默认） | 80mm | 72mm | 576 |
| 58mm | 58mm | 48mm | 384 |

**长度自适应**：连续纸卷，按内容长宽比无限延伸。

---

### 末尾走纸：默认「打完立刻停」

**问题**：以前打完会多吐一段白纸（约 18mm），撕纸时浪费。

**原因**：三处叠加 —— 代码末尾 `\n`×3（11.3mm）+ 模板 `{FEED:2}`（7.5mm）+ 编辑器默认走纸 3 行。

**已修复**（默认值全部改为 0）：

| 参数 | 默认值 | 说明 |
|---|---|---|
| `feed` | **0** | 末尾走纸行数 |
| `cut` | **False** | 不发切纸指令 |
| `trim` | **True** | 自动裁掉底部全白行（省 ~7mm） |
| `tear_mm` | **0.0** | 撕纸补偿（想让纸多出来一点时用） |

**效果**：打完收完数据立即停，**不多吐一张纸**。

**想微调**（编辑器界面里都有）：

| 需求 | 怎么调 |
|---|---|
| 想留一点边好撕 | 「撕纸补偿」调 2~5 mm |
| 想多走几行 | 「末尾走纸」调 1~3 行 |
| 想保留底部空白 | 勾「保留底部空白」 |
| 要发切纸指令 | 勾「切纸」 |

命令行对应参数：`--tear 5` / `--feed 2` / `--cut` / `--keep-blank`

> 走纸用 `ESC J n` 精确到 **0.125mm**（一个 `\n` ≈ 3.75mm，太粗糙没法微调）。

### 弹窗预览的竞态保护

外部打印 → 桥接发现 `job.pdf` → 弹编辑器。若桥接随即把文件归档，
编辑器可能读不到。已修复：弹窗前先在 `spool/inbox/` 留一份**稳定副本**，
编辑器载入的是副本，原文件归档互不影响。

---

## 八、文件清单

| 文件 | 用途 |
|---|---|
| **`mpt3editor.py`** | ★ 图形编辑器（输入+实时预览+打印） |
| **`textdoc.py`** | ★ 文本排版引擎（标记语法 → 位图） |
| **`mpt3bridge.py`** | ★ 虚拟打印机 + 桥接服务（含弹窗预览） |
| **`imgpipe.py`** | ★ 图像流水线 + 打印预览引擎 |
| **`mpt3.py`** | 主驱动（ESC/POS 指令构造 + BLE 发送） |
| **`mpt3d.py`** | 打印守护进程（常驻连接） |
| **`install_shortcuts.py`** | 创建桌面/开始菜单快捷方式 |
| **`autostart.py`** | 开机自启管理（注册表 Run 键，用户级） |
| `bench.py` / `e2e.py` | 性能基准（用 `ESC @` 载荷，不耗纸） |
| `prt_scan.py` / `prt_gatt.py` / `prt_winrt.py` | 侦察与排障 |
| `probe*.ps1` / `vprinter_*.ps1` / `set_prefs.ps1` | 系统探针与验证脚本 |
| `_test_polarity.py` | 极性自检（5 项全部通过） |

---

## 九、命令行速查

### 虚拟打印机管理

```powershell
python mpt3bridge.py install      # 安装
python mpt3bridge.py uninstall    # 卸载
python mpt3bridge.py status       # 状态
python mpt3bridge.py test         # 生成测试页 PDF
```

### 桥接服务

```powershell
python mpt3bridge.py watch                       # 只预览（不出纸）
python mpt3bridge.py watch --popup               # ★ 自动弹编辑器预览
python mpt3bridge.py watch --live                # 真打印
python mpt3bridge.py watch --live --confirm      # 每次确认（最省纸）
python mpt3bridge.py watch --dither bayer        # 文字/表格优化
python mpt3bridge.py watch --paper 58mm          # 58mm 纸
```

### 编辑器

```powershell
pythonw mpt3editor.py                # 打开编辑器（无控制台）
python  mpt3editor.py 文档.pdf        # 打开并载入文件
```

### 快捷方式

```powershell
python install_shortcuts.py          # 重建桌面/开始菜单图标
```

### 直接打印（不用虚拟打印机）

```powershell
python mpt3.py scan                   # 扫描
python mpt3.py test                   # 自检页
python mpt3.py text "你好喵~"
python mpt3.py qr "https://x.com"
python mpt3.py barcode "ABC123"
python mpt3.py image photo.png
python mpt3.py receipt                # 示例小票
python mpt3.py status                 # 查状态（不出纸）
```

### 图像处理

```powershell
python imgpipe.py papers              # 纸张规格
python imgpipe.py dithers             # 抖动算法说明
python imgpipe.py info x.png          # 只看信息
python imgpipe.py preview x.png -o p.png
python imgpipe.py escpos x.png -o j.bin
```

---

## 十、Python API

### 最简单：守护进程

```python
import mpt3d
mpt3d.print_text("你好喵~")
mpt3d.print_qr("ORDER:12345")
mpt3d.print_test()
```

### 图像流水线

```python
import imgpipe

pages = imgpipe.load_pages("photo.jpg")          # 或 .pdf
gray = imgpipe.prepare_gray(pages[0], width=576,
                            auto_level=True, sharpen=1.0)
img1 = imgpipe.dither(gray, method="floyd")

# ★ 生成预览（不出纸）
imgpipe.render_preview(gray, img1, paper="80mm").save("preview.png")

# 组装 ESC/POS
job = imgpipe.build_job(img1, heat=(7, 80, 2))
```

### 底层 ESC/POS

```python
import asyncio
from mpt3 import BlePrinter, Pos

p = Pos().init()
p.align("center").size(2, 2).bold(True).line("喵喵便利店")
p.reset_size().bold(False).align("left")
p.line("小鱼干 x3    15.00")
p.line("-" * 32)
p.align("right").line("合计: 15.00")
p.qr("ORDER:12345", module=5)
p.feed(2).cut()

async def main():
    pr = BlePrinter(chunk=512, response=False)
    if await pr.connect():
        await pr.send(p.build())
        await pr.disconnect()

asyncio.run(main())
```

---

## 十一、排障

| 症状 | 原因 | 解决 |
|---|---|---|
| `TimeoutError` 连不上 | Windows 僵尸连接 | `python mpt3.py unpair` |
| 连上但 GATT 服务为空 | 同上 | 同上 |
| 找不到设备 | 未开机 / 手机APP占用 / 休眠 | 开机；断APP；按走纸键 |
| 打印乱码 | 编码不对 | 用 GB18030（已内置） |
| 打印缺行 | 包太大丢包 | 减小 `--chunk` 或加 `--response` |
| 图片太黑/太淡 | 阈值或浓度 | `--gamma` `--brightness` 或 `--heat` |
| 文字模糊 | 抖动不适合 | 换 `--dither bayer` |
| 打印没反应 | 桥接没跑 / 没加 `--live` | 检查 `mpt3bridge.py status` |
| 打出来空白 | 纸装反 | 热敏纸光面朝打印头 |
| 编辑器打不开 | 缺 Pillow | `pip install Pillow` |
| 二维码/条码太大 | 数据太长 | 缩短内容或降低字号 |
| 中文显示成方框 | 字体缺失 | 确认 `C:\Windows\Fonts\msyh.ttc` 存在 |

### 调试技巧

```powershell
# 只看转换效果，完全不碰打印机
python mpt3bridge.py convert x.pdf -o x.bin

# 极性/打包自检
python _test_polarity.py
```

---

## 十二、安全与省纸原则

- ✅ **默认预览模式** —— 不加 `--live` 绝不出纸
- ✅ `--confirm` —— 每次打印前等回车
- ✅ `bench.py` / `e2e.py` 用 `ESC @` 载荷，**零消耗**
- ✅ `unpair` 只影响这台打印机，不动耳机/鼠标
- ✅ 守护进程只监听 `127.0.0.1:9527`，不对外网开放

---

## 十三、关于"要不要换低级语言"

**不需要**，基于实测：

1. **瓶颈不在 CPU** —— 57KB 传输 0.23s，绝大部分是蓝牙射频时间
2. **瓶颈在 BLE 握手** —— 1~7s 由 OS 协议栈 + 硬件决定，C 一样要等
3. **瓶颈在机芯** —— 50~80mm/s 是物理限制

**该优化的三件事**（已实现）：
- ✅ **连接复用** → `mpt3d.py` 守护进程（5s → 10ms）
- ✅ **增大 chunk** → 512 字节/包（比 20 字节快 360 倍）
- ✅ **无响应写入** → 吞吐提升 20 倍

**何时才需要低级语言？**
- 改蓝牙协议栈底层（伪造 HCI、绕过配对）
- 嵌入 ESP32 单片机直接驱动
- 实时性 <1ms 的控制（打印场景不需要）

---

## 开源协议

本项目基于 [GNU AGPL-3.0](LICENSE) 开源。

