# 时间线与画面接口

`P/edit.json` 只描述本片。brief 可省略或写一句话。工程保留旧字段兼容。时间用秒，剪口按帧量化，区间左闭右开。

- `story` 追踪必要的原声，如 `[{"label":"转念","marks":[12.6,31.2]}]`。marks 取原素材有声位置，src 默认 host。constraints 可存本期明确要求。
- `cuts` 为声画共用主轨，如 `[{"src":"host","start":12.38,"stop":17.12}]`。可调 db、fade_in、fade_out、voice_gain、anchor 横向裁剪。两段对白之间可在后段设置 `crossfade: true` 借用原声余量，见[气口与剪口](sound.md#气口与剪口)。主轨用 fill 满幅。另一位讲述者设 dialogue 为 true。作品原声段默认撤外加声。每次改剪口先 remap，读 analysis/mapped.json 的 story、check_words 及 sequence 末项 end。人工字幕单独校正。
- 其余位置用成片绝对秒。连续铺满 scenes，如 `{"at":0,"end":4.74,"base":"host"}`。host 显示原片。干净人像自动与原件比对。带图层的人像也可用 roi 指明未遮挡区域 [左,上,右,下]。film 放主轨作品，stage 建空间。bg 为六位 RGB 或 0–6 环境。可选 beat 章名、motif 同一主体、callback 回扣、inspect 试帧秒数列表。
- `captions` 如 `[[0.1,1.8,"那天我第一次坐上夜班车",{"y":1324,"break_after":"那天我第一次"}]]`。第三项存完整校对稿。默认自动折行，指定前缀只改变画面，兼容旧稿的 |。style 从全局到场再到单条覆盖。可调 size、font、tracking、leading、x、y、width、color、shadow。重音可用 mode=punch、delay、focus。自绘排版时 mode=off，仍有完整 SRT。
- `check "$P"` 和渲染按当前剪口重算原声，核对错位重复和漏句。报出疑点请先回听。仅对确认的误转写可在 edit.json 按条写 `"caption_verified":[[原声映射到成片的起秒,"映射原文含标点","回听依据"]]`。

最小单位示例。原声第 2 至 8 秒在 50 fps 下占 300 帧，标记的第 5 秒落在成片第 3 秒。

```json
{
  "fps":50,
  "cuts":[{"src":"host","start":2,"stop":8}],
  "story":[{"label":"转念","marks":[5]}],
  "scenes":[{"at":0,"end":6,"base":"host"}],
  "captions":[[0.2,2,"我停了一下"],[2.8,5.6,"后来我改了主意"]]
}
```

## 原生图层

按[三平台可读区](mobile.md)布置文字和核心物件，环境满幅展开。1080 × 1920，原点左上，坐标为中心，角度为弧度。layers 从后往前，可各有 at、end。每层选一项。

- src 用素材编号，offset 为源内秒，decode 是偶数宽高。默认 native。非人像运动素材可试 motion=flow，回看交叠处。speaker 用 circle 或 window 取同步人物。
- text 可带 font（[字族与字重](visuals.md)或有授权的字体路径）、color、cascade。bar 填颜色，pose 给 w、h。svg 可内联矢量路径，见[实拍和矢量接口](visuals.md)。
- pose 数字可换成等分关键帧，如 `{"x":[445,520,508],"w":430,"h":540,"ry":[-0.32,0.04]}`。通用 a、rot、rx、ry。媒体用 w/h、z、cx/cy、r、sh、sp、shine。字用 size、tr、width、shade、be、th、side。
- transition 可用 cut、push、pull、shutter、drift、pop、custom，duration 单位秒。想让运动跨场延续，直接用连续成片时间驱动。

## 自由合成

在本期 scenes/draw.py 写函数，场内用 draw 或 render 指定函数名。仅运行亲自编写或审过的本期代码。ctx 提供 time、local、u、frame、host 原片只读视图、scene、plan、project、build 和 beats。beats 把各组原声点映射到剪后秒数，重剪后仍跟随同一句话。

`draw(stage,ctx)` 在图层之后绘制。下例让一行字在声调改变时从场景的遮挡边缘出现，文案、位置与宽度取自当场。先取 `ROOT=$("$TF" root)`，底层见 `"$ROOT/studio/stage.py"` 与 `"$ROOT/studio/native/stage.metal"`。

```python
from studio.stage import words
from studio.techniques import phase

def surface(stage, ctx):
    s = ctx["scene"]
    t = ctx["beats"][s["cue"]][0]
    u = phase(ctx["time"], t - .10, t + .26)
    words(stage, s["copy"], s["left"], s["y"], s["size"], "B", s["ink"],
          side=1, width=s["width"], clip=(0, 0, u, 1))
```

`render(img,ctx)` 在 draw 后、字幕前接管整帧。返回同尺寸 1920×1080×3 uint8 BGR。custom 转场中 previous 是上场末帧，blend 是进度，过渡结束 previous 为 None。运动双画面可自行读取同步片段。不要在每帧重开媒体。工具可拆用，单位见 `"$ROOT/studio/techniques.py"`。

```python
from studio.techniques import reveal

def cross(img, ctx):
    if ctx["previous"] is None:
        return img
    # 例用当前画面亮度分布，也可传来自场景的深度或跟踪遮罩
    field = img[:, :, 1].astype("float32") / 255
    return reveal(ctx["previous"], img, field, ctx["blend"], .12)
```

实拍、资料、Blender 或其他引擎的输出都能通过 `"$TF" add "$P" 编号 文件 --credit "作者及作品" --rights "使用范围"` 导入，公开出处加 --url。自定义函数额外用到的素材编号写入 references，纳入指纹与署名。自建 Cycles 场景用 [sets 或 set](visuals.md)。
