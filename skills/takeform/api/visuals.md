# 同一帧里的实拍、三维与矢量

全片按剪后绝对秒放置场景，层从后往前合成。先明确本句要让人看见的变化，再决定用哪种手段。原片的手势和物体常是最有说服力的起点。

跨媒介的[满幅定位、路径显现、字形开窗和三维跟随点](editorial.md#同一特征点几个独立接口)可以共用 ctx["pin"]。先在场内安排来源与动作，再画依赖该点的图形。

## 实拍与照片

`"$TF" add "$P" pier "本地高清素材" --credit "作者和作品" --rights "实际许可范围" --url "公开出处"`。本期自有素材可省略网址。先 `"$TF" plates "$P" pier` 查看实际画面与分辨率。不要把示意镜头当成本人经历。选片时比较动作、光线、视线和空间，也比较同一句保持真人的效果。

在 layers 放 `{"src":"pier","offset":1.25,"anchor":0.37}`。原始声音仍走主轨。默认满幅，anchor 控制横片取景，0 到 1 从左到右。默认按目标高度从源画面缩放和裁切。需要摇移可用 pose.cx 的关键帧，保留所需视野，或用 decode 明确解码像素。照片走原尺寸纹理。用 focus 标画面内必须可读的细节。

## Blender Cycles 与 AgX

为本期写 scenes/名字.py，入口 setup(scene,ctx) 设置物体、摄影机和空间，frame(scene,ctx) 可选。代码示例见[两帧测试](../../../tests/physical.py)。ctx 有 fps、frames、width、samples、data、assets、studio 和 light。逐帧还有 i、t 和 u，分别为从 0 起的帧、秒和 0–1 进度。studio() 放置三盏柔光灯，也可自行布光。内置 Cycles 自动选择可用的 GPU 或 CPU，降噪、持续场景和 AgX 均已设置。

在 edit.json 顶层 sets 声明 `[{"id":"glass","kind":"scene","rig":"prism","frames":100,"width":1080,"samples":32,"alpha":true,"data":{"angle":0.3}}]`，对应 scenes/prism.py。需要本期素材时写 assets 编号列表，路径由 ctx["assets"] 提供。也可单次执行 `"$TF" set "$P" glass scene --rig prism --frames 100 --width 1080 --samples 32 --alpha`，在本期 layers 中用 `{"src":"glass"}`。透明镜头使用 RGBA 无损 MOV，实体场景默认 BT.709 MP4。按成片帧率输出。脚本只用本期亲自编写或审过的文件。

先用独立编号、较低分辨率和几帧实测光影。正式输出时核实接触面、透视、材质、遮挡、速度与起落。相同脚本、镜头数据、帧率、素材与版本可复用。改稿另取编号，保留旧成果。内置 dial 和 track 可继续使用，track 表达真实音轨，不作通用科技背景。

## Skia 矢量与画面合成

Mac 由 Metal 执行，Windows 由 WebGPU 执行。同一份场景代码可用同样的图层、材质与动画参数。

静态 SVG 直接内联。例如 `{"svg":"<svg viewBox='0 0 200 200'><circle cx='100' cy='100' r='80' fill='#ff7820'/></svg>","pose":{"w":360,"h":360,"y":[820,720]}}`。使用自含 SVG 路径，复杂滤镜、浏览器脚本或外联资源不在此接口范围内。动作交给 pose 或 draw.py。固定 SVG 自动缓存。

在本期 draw.py 用 Skia 路径、渐变、曲线、遮罩、剪裁或文字轮廓。画布是真实透明像素。再交由合成器做透视、折弯、遮挡或景深。只在局部变化时使用小画布。

```python
import skia
from studio.stage import ease

def trace(stage, ctx):
    u = ease(ctx["u"])
    def paint(c):
        path = skia.Path()
        path.moveTo(0, 230)
        path.cubicTo(260, 260, 420, 20, 740, 56)
        line = skia.PathMeasure(path, False)
        portion = skia.Path()
        if line.getSegment(0, u * line.getLength(), portion, True):
            c.drawPath(portion, skia.Paint(Color=0xffca4b21, AntiAlias=True,
                       Style=skia.Paint.kStroke_Style, StrokeWidth=7))
    stage.vector(paint, y=715, w=740, h=280, scale=2)
```

## 排字

`"$TF" fonts` 列出已核验字体、轴范围和许可文件。HarfBuzz 负责字形选择和字偶间距，Skia 绘制轮廓。font("serif:650",92).path("标题",2) 可取字形路径，基线在原点。原生 words 和字幕共享字宽。默认兼容旧别名 B、b、m、r、K、F、S，自定义字体也可给本机路径。

|用途|别名|字体|
|---|---|---|
|正文、清晰字幕|sans|Noto Sans SC|
|叙事标题、长文|serif|Noto Serif SC|
|窄标题、手写、圆润展示|display、brush、round|站酷庆科黄油体、马善政、站酷快乐体|
|几何英文、时尚衬线|grotesk、book|Space Grotesk、Bodoni Moda|
|窄数字、等宽数字|figure、mono|Barlow Condensed、IBM Plex Mono|

例如 style 设置 `{"font":"grotesk:600+sans:630","size":72,"tracking":1,"leading":1.2}`。加号按顺序补缺字。标题可另用 book:700+serif:650，数字用 figure。tracking 是字距像素，leading 是行高倍数，punch 的 small_font 控制小行。变量轴由 fonts 列出，按片选择。大幅推近时给轮廓足够的栅格化分辨率。各家族原件和许可按[固定清单](../../../studio/fonts.json)下载，[OFL 使用说明](https://openfontlicense.org/ofl-faq/)适用于商业设计，分发字体时保留对应授权文本。

## 物件与现场共用镜头

`"$TF" plates "$P" pier --at 1.25 --span 2.8 --anchor .37` 在实际用段的前、中、后并排给原构图和 9:16 取景。crop_height_px 是理想满幅时能用到的原始高度。预览只模拟固定取景，移动摄影、叠字和色调要用 study 在成片帧率下合看。先核对镜头里的年代、地点、人物动作是否支持原话。无须为了换画面牺牲一个真实的停顿。

**选择建造方式。** 有接触、折射、穿插、复杂互影或连续运镜的镜头，用正常的逐帧 Cycles。多个可独立调度的物件可以分格拍一组真实光照角度，再由合成器逐帧计算几何轮廓，用不同的时序、深度和焦点合成。按本期需要设计动作和实渲角度密度。分格调度在屏幕上按深度排序，不能替代几何相交和实时反射。

在任意本期 rig 里，`ctx["kit"]` 提供 [通用造型与镜头工具](../../../studio/blender/objects.py)。surface 用线性 RGB、金属度、粗糙度、涂层和微表面，finish 给自建网格倒角。body 生成有厚度的圆角实体，group 用于转轴和父子关系，camera 控制焦距、正交尺度或光圈与对焦对象。使用本人或已核对授权的图片时，add 并在 sets 的 assets 声明编号，通过 `print_file=ctx["assets"][编号]` 和 imprint 把图案映射到局部 +Z 面。透明图案保留底材。商标只作对应对象的准确识别，另查授权和署名范围。不要把示意做成用户实际用过的证据。

[可运行例子](../../../tests/physical.py) 的 SAMPLE 在透明画布上下各建一个物体。将其中 setup 和 frame 放到本期 scenes/product.py，另登记一张名为 print 的本期插画。下面给出接口尺寸。物件的造型、旋转轴、灯位、印刷内容都可重新设计。

```json
{"id":"parts","kind":"scene","rig":"product","assets":["print"],"alpha":true,
 "grid":[2,1],"frames":31,"width":1080,"samples":24}
```

把该对象放在 sets 数组内。确认后运行 `"$TF" sets "$P"`，或单独 `"$TF" set "$P" parts scene --rig product --asset print --alpha --grid 2 1 --frames 31 --samples 24`。行列从左上角数起，每格四周留透明像素。首次输出时提取每个姿态的真实轮廓。渲染页、派生关系、贴图来源和校验值留在本期。更改模型或材质后换编号。需要封装本地帮助函数时把影响渲染的版本值写进 data。

在真人或实拍上叠 `{"src":"parts","part":0,"pose":{"w":330,"x":[420,530],"y":614,"view":[0,1,0.6],"rot":[-0.1,0.1],"sh":0.18}}`。part 从 0 开始，view 为 0 到 1 的实渲姿态进度。w 指该物件所有姿态的最大边长，避免翻转时宽度被强制拉齐。每格中心按可见轮廓居中，需偏心物理支点时用常规逐帧镜头。a、blur、sh、sy、sp、pad 分别调透明度、虚焦、接触影、影位、柔度和边缘留量。分格物件默认检查完整轮廓。仅作氛围的个别物件可在层上选 core=false。

在 draw.py 里可用 `ctx["prop"]("parts", part=1, view=ctx["u"], x=440, y=600, w=260)`。先在计划的 references 登记 parts。需要纵深时调用下方函数，位置和焦平面可以随原声变化。z 越靠近眼睛，物体越大。最后用 study 检查遮挡的先后，标识需要有一段清楚可辨的落点。

```python
from studio.props import space

def depth(stage, ctx):
    t = ctx["u"]
    objects = [
        dict(src="parts", part=0, position=(-.85, .4, 1-t), size=1.28, view=t),
        dict(src="parts", part=1, position=(.85, -.5, t), size=1.28, view=1-t),
    ]
    space(ctx, objects, eye=(0, 0, 6), target=(0, 0, 0), focal=870,
          center=(514, 700), focus=5+t, defocus=8)
```

## 实拍里的定位与对照

把观众要辨认的东西留在真实环境中。比较摄影方向、光源、透视、动作惯性和景深，决定是贴在物件上、让模型从现场显出来、用相似动作接下一镜，还是让原画面独立讲完。对真实地点、工具、作品和事件，先找有出处的图像、界面、实物或操作。说明性重建和生成演示要让观众分得清。取得授权的原件用 add 登记，署名、许可、裁切或改动说明随来源交付。

**定位点跟随取景。** 在照片或视频层写 `"pins":{"tip":[[0.42,0.54,0.57],0.48]}`。两个坐标都从原图左上角按 0 到 1 表示。数字为固定点，数组为这一层时长内等分的运动关键点。动态物件需要按原片所见标点或从本期跟踪数据给值。合成器把源点换算到实际的选区、推近、旋转和透视投影上，给当前帧 draw 使用。定位不会把裁掉的点强拉回边缘。画幅内读数与主体仍按 subject、focus 或最终轮廓检查。

例如用本期拍到的手势、刻度或工具端点带出一条轨迹。以下函数在同一帧读取定位和原声时钟，绘制随该点运动的局部矢量线。形状、配色、时机和需要强调的动作均由本期决定。也能把同一位置交给 `ctx["prop"]` 的 x、y，让物体在准确的位置接手。

```python
def detail(stage, ctx):
    point = ctx["pin"]("tip")
    if point is None:
        return
    x, y = point
    def draw(canvas):
        import skia
        pen = skia.Paint(AntiAlias=True, Color=0xffe2b274, StrokeWidth=3)
        canvas.drawLine(8, 45, 8 + ctx["u"]*142, 8, pen)
    stage.vector(draw, x=x+72, y=y-18, w=160, h=54, core=True)
```

**把结果做给人看。** 同一操作前后尽量给观众可比的参照。按讲述需要设计可观察的变化，例如同一份数据加工前后的差异、结构受力时的变化、一次失败后的第二次尝试。实录能说明的直接看实录。需要计算或模拟时，用本期参数驱动实际结果，图示里的条件和正在执行的动作一致。人的判断可通过一次选择、偏差或改动显现。一个交代清楚的连续镜头也可以完成整段。

- 照片或视频层可用 `"clip":[0,0,[0,1],1]` 沿图层坐标展开，露出下面对齐的参照。也能让起点、终点或任一边随动作变化。用于比较时让前后帧共享摄影机和裁切。需要按纹理、深度或亮度显现时用 techniques.reveal。
- draw 中的本期照片可直接 `ctx["still"]("sample", 540, 960, 1080, 1920, z=1.05)`。在本场 `references` 登记引用的图片、贴图或物件编号。缓存、署名、候选复用比对和审片都会读到它。全片共享的旧式顶层 references 仍可用。透明切片可用 studio.fusion.cutout 沿实际轮廓投影。
- 让动作与原话共同决定结果的出现时刻。需要对照特定变化时在场内 inspect 填成片秒。三处以上可见标记会优先让审片抽样比较起始、居中和最后一个标记。具体时间取决于动作，允许一镜不切。跨镜时可沿用同一 motif，在 callback 写出这次回来观众会多看到什么。

## 连续三维与成片测量

新建的多姿态透明分格默认 `"sampling":"mesh"`。Blender 随 Cycles 保存经过修改器的刚体网格、层级变换和相机矩阵，合成器用实际输出帧的 view 重新投影三角形，用邻近实渲姿态采样光色，处理深度、边缘抗锯齿和轮廓接触影。多列多行、正交和透视机位可以共用该接口。增加成片时长时无需让角度一格格跳动。用一组足以表达曲线的相近姿态，急转、遮挡关系切换和高光快速变化处增加实渲取样。

这一路径在相邻姿态之间线性插值投影顶点，适合几何稳定的实体和铰接部件。顶点变形、粒子、强折射、运动模糊、复杂穿插和快速露出新表面宜整镜逐帧 Cycles。刻意停格、离散状态可用 `"sampling":"keys"`，单次 set 可传 `--sampling keys`。历史物件仍按原索引播放。想改善旧镜头的步进感，沿用造型脚本、换物件编号重建并对照样片。

原生 part 层改变 view 时，check 提示抽测位置，go 在成片中跟踪局部特征。自绘、快速跨幅或多物件可在本场加 `"motion_probe":{"at":12.2,"span":2.4,"roi":[300,520,690,946]}`。用场内成片秒、时长和左上右下像素框住有纹理的主体，避开字幕、切换和背景运动。可直接比较相同时间的两个导出。

```sh
"$TF" motion "$MOVIE" --at 12.2 --span 2.4 --roi 300 520 690 946 --against "$EARLIER"
```

measured 为成功跟踪的三帧窗口数。change_p90_px 是特征点相邻位移变化的逐帧中位数再取第 90 百分位，inspect_at 指向变化最大处。自动匀速、刻意停顿、机械碰撞与低帧率实拍要按意图分开看。比较相同分辨率、帧率、画面区域、动作和时间范围，结合真实速度回放。没有足够纹理或镜头运动离开框时重新取样。

## 同片与跨期素材查重

省略备选编号时，先看 within 与 within_count。按场追踪图层、references、派生素材和自建物件，列出再次出现的成片秒、上次出现位置与原因。场内声明和图层同时引用不算跨场复用。只有全局声明而没有场内归属时，不能推断它在哪一秒出现。music 单独按[乐句与空间](sound.md#整片的乐句与空间)检查。

新构建还在最终编码上对照各场前、中、后三个时刻的明暗结构，避开常规字幕区域，跨场找可能只换文字的近似设计。看到 echoes.jpg 时左右对看，再按 inspection.json 的 echoes 回放。缩图、主体移动、裁切和稀疏排版可能误报或漏报。不要通过换文件名、换色、增加装饰来消除提示。核实同一证据、长动作的延续和有意回扣是否让意思向前走，再决定保留或重做。

挑选时用 `"$TF" reuse "$P" 素材甲 素材乙`，省略编号按剪辑计划选用的素材检查，包含自绘引用和物件贴图。check 与 go 的 preview.reuse 也给摘要。画面对照同一工作区其他期的已交付构建，排除本期改稿、原声主讲人、未选备料、纯音频和本期程序自建模型。旧版工作区首次抽样后按摘要缓存。过往原件不在工程内且无留存指纹时，只能核实已有文件摘要和来源。

same_file 是同一内容，same_source 是同一来源页或素材编号，similar_picture 是相似静帧或按顺序匹配的画面指纹。后两项需要看实际画面。优先另选贴合的新素材，真实证据、专门回扣或用户指定的复现可以保留。earlier_assets 与 earlier_visual 的差、skipped_releases 和 current_without_frames 表示覆盖缺口。抽帧可能漏掉短片段、重度裁切、变色或镜像，空记录只说明没有可比历史。

换电脑可直接沿用本地工作区。只迁移历史时，按本人授权执行 `"$TF" reuse "$P" --export "$FILE"`，用新路径导出已交付素材的摘要、来源散列、期号散列、画面指纹和配乐指纹。新机把清单放在新工作区 `work/takeform/previous-media.json` 即可自动比对，也可单次传 `--history "$FILE"`。文件不含视频、帧图、原文、网址或本机路径，仍按私人资料处理。新装只带工具和测试数据。
