"""将任务声明的材料转成模型可接收的图片内容。

以任务输入文件所在目录为数据根，验证相对路径和符号链接限制后读取 PNG 或 JPEG。
图片转成 data URI，并和材料用途、真实源页码以及从 1 开始的会话序号一同发送。
会话序号用于模型引用，解析时再映射回真实材料 ID 和源页码。
增加材料格式或修改图片输入包装方式时查看这里。
"""

import base64
from pathlib import Path


def image_materials(task, inputdir):
    images = []
    for material in task["materials"]:
        path = inputdir
        for part in Path(material["relative_path"]).parts:
            path = path / part
            if path.is_symlink():
                raise ValueError("symbolic_material_path")
        if not path.resolve().is_relative_to(inputdir.resolve()):
            raise ValueError("unsafe_material_path")
        media_type = material["media_type"]
        if media_type not in ("image/png", "image/jpeg"):
            raise ValueError("unsupported_image_type")
        encoded = base64.b64encode(path.read_bytes()).decode("ascii")
        images.append(f"data:{media_type};base64,{encoded}")
    return images


def with_images(instructions, materials, images):
    content = [{"type": "text", "text": instructions}]
    for index, (material, uri) in enumerate(zip(materials, images), 1):
        content.extend([
            {"type": "text", "text": f"【材料索引 page={index}】源页={material['page_index']}，"
                                     f"材料编号={material['material_id']}，用途={material['role']}"},
            {"type": "image_url", "image_url": {"url": uri}},
        ])
    return content
