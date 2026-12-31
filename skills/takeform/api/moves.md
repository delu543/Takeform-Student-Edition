# 用动作讲清一个变化

- **落字**。在 scenes/draw.py 中用 `from studio.moves import kinetic`。到重音前略早入画，`kinetic(stage, "还年轻", ctx["local"], y=540, size=104, face=face, color=ink_color)` 按字面宽度落稳。长句仍交给字幕，检查字重和背景明暗。
- **视线接力**。下个镜头需要接住同一物体时，`match((.5,.5),(470,650),(540,815),(430,455),ctx["u"],roll=.08,zoom=1.1)` 产生 stage.p 的位置、尺寸和旋转参数。核心信息用 protect 核整段投影。
- **从主体打开**。在 draw.py 导入 `from studio.moves import aperture`。为入场设置 transition=custom，render=aperture，duration=0.32，pivot 用主体中心，关键读数可另填 focus。用光圈、钟盘或瞳孔的轮廓动机决定是否使用。任意场景也可用 techniques.reveal 自定遮罩。
- **布光**。Blender 内用 `kit=runpy.run_path(str(repo/"studio/blender/lighting.py"))`，`kit["configure"](bpy.context.scene,32)` 后调用 `kit["studio_rig"](size=1.4,energy=.85)`。物体在原点，按比例改变灯距、光源面积和功率。softbox 可单独摆光。Cycles 在 Mac 优先 Metal，在 Windows 依次检测 OptiX、CUDA、HIP、oneAPI，设备不可用时选 CPU，保留降噪和持久化，长采样按收敛停止。
- **摄影机**。从 studio.moves 导入 shoot。将每个动态层作为含 image、at=(x,y,z)、width 的字典传入 `shoot(stage, planes, eye=(x,y,z), focus=z_focus, focal=f, iris=diameter)`。单位一致，向右、下、远为正。镜头位置和焦面逐帧变化，透视、排序和离焦同步响应。画内重要物不传 bleed。原片人物始终保留原生清晰度。需要实体相交、反射与遮挡关系时自建真正三维空间。
- **声音对位**。从 studio.moves 导入 cue。把 `cue(src, duration, event=source_s, at=spoken_s, start=lo, end=hi, db=gain)` 加到 music 或 effects。指定素材里真实的声音落点，函数在可用范围内裁首尾，将落点对准说话人的动作，保留自然速度。听清句尾再决定是否留这声。

## 局部重做

标准图层按镜头自动缓存。希望自绘也能精确复用时，设顶层 `"draw_scope":"scene"`。仅适用于无隐藏状态、只读本场、时间、主轨、原声锚点和已登记 references 的函数。额外文件放在 scenes 内，字体与代码更新会使关联自绘失效。场景参数放在本场 JSON，方便只改一个镜头。涉及其他场次或整个计划时省略此选项，使用完整依赖。自定义总谱默认读取完整计划。

全幅 stage 且不读人物时可在场内写 `"uses_host":false`，此时 ctx["host"] 为空。不要用它处理需要人像的镜头。缓存局限本期，命中后依然核原件摘要、全片时钟和技术质量。
