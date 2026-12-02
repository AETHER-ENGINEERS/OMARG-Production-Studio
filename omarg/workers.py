"""Explicitly connected ACE-Step API worker. No network requests on application launch."""

import json
from urllib.parse import urlparse, urljoin
from urllib.request import Request, urlopen
from uuid import uuid4


class Worker:
    def __init__(self, base):
        base = base.strip().rstrip("/")
        parts = urlparse(base)
        if (
            parts.scheme not in ("http", "https")
            or not parts.hostname
            or parts.username
            or parts.password
        ):
            raise ValueError("Enter an HTTP or HTTPS worker address.")
        self.base = base

    def request(self, path, body=None, raw=False):
        url = urljoin(self.base + "/", path)
        if (
            urlparse(url).netloc != urlparse(self.base).netloc
            or urlparse(url).scheme != urlparse(self.base).scheme
        ):
            raise ValueError("The audio result belongs to a different worker.")
        req = Request(
            url,
            data=json.dumps(body).encode() if body is not None else None,
            headers={"Content-Type": "application/json"} if body is not None else {},
        )
        with urlopen(req, timeout=30) as response:
            if raw:
                return response.read()
            root = json.load(response)
        if root.get("code", 200) != 200 or root.get("error"):
            raise ValueError(str(root.get("error") or root.get("data")))
        return root["data"]

    def models(self):
        return [m["name"] for m in self.request("/v1/models")["models"]]

    def catalog(self):
        models = self.request("/v1/models")["models"]
        result = {}
        for model in models:
            name = model["name"]
            tasks = model.get("task_types", [])
            if not tasks:
                # The ACE-Step 1.5 manual defines repaint for its stock v15 families.
                tasks = (
                    ["text2music", "repaint"]
                    if name.lower().startswith("acestep-v15-")
                    else ["text2music"]
                )
            result[name] = tasks
        return result

    def submit_audio(self, settings, audio):
        boundary = uuid4().hex
        parts = []
        for key, value in settings.items():
            val = str(value).lower() if isinstance(value, bool) else str(value)
            parts.append(
                (
                    f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n'
                    + val
                    + "\r\n"
                ).encode()
            )
        parts.extend(
            [
                (
                    f'--{boundary}\r\nContent-Disposition: form-data; name="src_audio"; filename="context.wav"\r\nContent-Type: audio/wav\r\n\r\n'
                ).encode(),
                audio,
                f"\r\n--{boundary}--\r\n".encode(),
            ]
        )
        req = Request(
            self.base + "/release_task",
            data=b"".join(parts),
            headers={"Content-Type": "multipart/form-data; boundary=" + boundary},
        )
        with urlopen(req, timeout=90) as response:
            root = json.load(response)
        if root.get("code", 200) != 200 or root.get("error"):
            raise ValueError(str(root.get("error") or root.get("data")))
        return root["data"]["task_id"]

    def submit(self, settings):
        return self.request("/release_task", settings)["task_id"]

    def poll(self, job_id):
        result = self.request("/query_result", {"task_id_list": [job_id]})
        item = next((r for r in result if r["task_id"] == job_id), None)
        if not item or int(item["status"]) == 0:
            return None
        if int(item["status"]) != 1:
            raise ValueError(
                "Worker failed: " + str(item.get("result", "unknown error"))
            )
        output = item["result"]
        return json.loads(output) if isinstance(output, str) else output
