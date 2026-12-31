"""Off-screen WebGPU implementation of the two Takeform render passes."""

from functools import lru_cache
from threading import RLock

import cv2 as cv
import numpy as np
import wgpu
from wgpu import BufferUsage as B, TextureUsage as T

from .runtime import NATIVE, read
from .safe import W, H

FORMAT = "bgra8unorm"
LOCK = RLock()


def device():
    # Keep software adapters as a last resort. A headless Windows machine can
    # still execute the same shaders via the Microsoft Basic Render Driver.
    def priority(adapter):
        kind = adapter.info["adapter_type"]
        return (kind == "CPU", kind != "DiscreteGPU", adapter.info["backend_type"] != "D3D12")

    failed = []
    for adapter in sorted(wgpu.gpu.enumerate_adapters_sync(), key=priority):
        try:
            return adapter.request_device_sync()
        except (RuntimeError, wgpu.GPUError) as exc:
            failed.append(str(exc))
    raise RuntimeError("没有可用的 WebGPU 设备，请检查显卡驱动。 " + " ".join(failed))


def attachment(view, clear, resolve=None):
    return dict(view=view, resolve_target=resolve, load_op="clear", clear_value=clear,
                store_op="discard" if resolve is not None else "store")


class Renderer:
    def __init__(self):
        self.d = device()
        self.q = self.d.queue
        self.canvas = self.target(W, H)
        self.stage = self.pipeline("stage")
        self.surface = self.pipeline("surface")
        filters = dict(mag_filter="linear", min_filter="linear", mipmap_filter="linear")
        self.sampler = self.d.create_sampler(**filters, max_anisotropy=4)
        self.linear = self.d.create_sampler(**filters)
        self.cache = {}
        self.uniforms = []
        self.frame = 0
        self.mesh_id = None

    def pipeline(self, name):
        shader = self.d.create_shader_module(code=read(NATIVE / (name + ".wgsl")))
        target = dict(format=FORMAT)
        options = {}
        vertices = []
        if name == "surface":
            vertices.append(dict(array_stride=16, attributes=[
                dict(format="float32x4", offset=0, shader_location=0)
            ]))
            options.update(multisample=dict(count=4), depth_stencil=dict(
                format="depth32float", depth_write_enabled=True, depth_compare="less-equal"))
        else:
            target["blend"] = dict(
                color=dict(src_factor="src-alpha", dst_factor="one-minus-src-alpha"),
                alpha=dict(src_factor="one", dst_factor="zero"),
            )
        return self.d.create_render_pipeline(
            layout="auto", vertex=dict(module=shader, entry_point="pose", buffers=vertices),
            primitive=dict(topology="triangle-list"),
            fragment=dict(module=shader, entry_point="paint", targets=[target]), **options,
        )

    def target(self, w, h, samples=1, fmt=FORMAT):
        return self.d.create_texture(
            size=(w,h,1), format=fmt, sample_count=samples,
            usage=T.RENDER_ATTACHMENT | (T.COPY_SRC if samples == 1 else 0),
        )

    def texture(self, image, key=None):
        h, w = image.shape[:2]
        static = key is not None and key >= 0
        levels = max(h, w).bit_length() if static and min(h, w) > 16 else 1
        record = self.cache.get(key)
        create = record is None or record[0] != (w, h)
        if create:
            tex = self.d.create_texture(
                size=(w,h,1), usage=T.COPY_DST | T.TEXTURE_BINDING, format=FORMAT,
                mip_level_count=levels,
            )
            record = [(w, h), tex, tex.create_view(), self.frame]
            if key is not None:
                self.cache[key] = record
        record[3] = self.frame
        if create or not static:
            for level in range(levels):
                if level:
                    w, h = max(1, w//2), max(1, h//2)
                    image = cv.resize(image, (w, h), interpolation=cv.INTER_AREA)
                self.q.write_texture(dict(texture=record[1], mip_level=level), image,
                                     dict(bytes_per_row=w*4), (w,h,1))
        return record[2]

    def bind(self, pipeline, *items):
        return self.d.create_bind_group(
            layout=pipeline.get_bind_group_layout(0),
            entries=[dict(binding=i, resource=x) for i, x in enumerate(items)]
        )

    def pixels(self, cmd, tex):
        self.q.submit([cmd.finish()])
        data = self.q.read_texture(dict(texture=tex), dict(bytes_per_row=tex.width*4),
                                   (tex.width,tex.height,1))
        return np.frombuffer(data, np.uint8).reshape(tex.height,tex.width,4)

    def compose(self, layers):
        with LOCK:
            cmd = self.d.create_command_encoder()
            enc = cmd.begin_render_pass(color_attachments=[
                attachment(self.canvas.create_view(), (.027,.032,.041,1))
            ])
            enc.set_pipeline(self.stage)
            for i, (obj, image) in enumerate(layers):
                if i == len(self.uniforms):
                    self.uniforms.append(self.d.create_buffer(size=160, usage=B.UNIFORM | B.COPY_DST))
                params = self.uniforms[i]
                self.q.write_buffer(params, 0, bytes(obj.f))
                group = self.bind(self.stage, dict(buffer=params),
                                  self.texture(image, obj.idn), self.sampler)
                enc.set_bind_group(0, group)
                enc.draw(6*48*6 if obj.f[6] or obj.f[7] else 6)
            enc.end()
            out = self.pixels(cmd, self.canvas)
            self.cache = {k:v for k,v in self.cache.items() if v[3]+38 >= self.frame}
            self.frame += 1
            return cv.cvtColor(out, cv.COLOR_BGRA2BGR)

    def mesh(self, serial, vertices, indices, pair, first, last, phase):
        with LOCK:
            h, w = first.shape[:2]
            if serial != self.mesh_id:
                self.vertices = self.d.create_buffer_with_data(data=vertices, usage=B.VERTEX)
                self.indices = self.d.create_buffer_with_data(data=indices, usage=B.INDEX)
                self.mesh_id = serial
            poses = self.d.create_buffer_with_data(data=pair, usage=B.STORAGE)
            stamp = np.array([phase, 4*pair.shape[1], 0, 0], np.float32)
            time = self.d.create_buffer_with_data(data=stamp, usage=B.UNIFORM)
            group = self.bind(self.surface, dict(buffer=poses), dict(buffer=time),
                              self.texture(first), self.texture(last), self.linear)
            out = self.target(w, h)
            color = self.target(w, h, 4)
            depth = self.target(w, h, 4, "depth32float")
            cmd = self.d.create_command_encoder()
            enc = cmd.begin_render_pass(
                color_attachments=[attachment(color.create_view(), (0,0,0,0), out.create_view())],
                depth_stencil_attachment=dict(view=depth.create_view(), depth_clear_value=1.,
                                              depth_load_op="clear", depth_store_op="discard"),
            )
            enc.set_pipeline(self.surface)
            enc.set_bind_group(0, group)
            enc.set_vertex_buffer(0, self.vertices)
            enc.set_index_buffer(self.indices, "uint32")
            enc.draw_indexed(len(indices))
            enc.end()
            return self.pixels(cmd, out)


@lru_cache(1)
def renderer():
    return Renderer()
