"""发出取证请求并校验回复。业务工作流提供取证定义和解码函数。"""

from ..tools.image_loader import with_images


class EvidenceAgent:
    def extract(self, run, prompt, stage, decode, *, attempts, model=None):
        images = run.load_images()
        for attempt in range(1, attempts + 1):
            content = with_images(prompt, run.materials, images)
            reply = run.chat(content, stage=stage, attempt=attempt, model=model)
            try:
                return decode(reply, run.materials, run.contracts)
            except ValueError as error:
                if attempt == attempts:
                    raise
                prompt += f"\n上次证据格式错误（{error}），请按格式重新提取并返回完整证据。"
