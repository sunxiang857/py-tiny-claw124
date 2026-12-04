"""项目配置：定位根目录、加载 .env（零第三方依赖）。"""
import os


def project_root() -> str:
    """internal/config.py -> 项目根目录"""
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_dotenv(path: str | None = None) -> bool:
    """把项目根目录 .env 里的 KEY=VALUE 读进环境变量。

    项目 .env 是用户显式写下的配置，**优先级高于从系统继承的同名环境变量**。
    原先用 setdefault 会导致机器里残留的旧 Key 把新填的 Key 悄悄盖掉，
    表现为"明明换了 Key 却一直 401"。

    提交前请删除 .env，避免把 API Key 打包发出去（见大作业要求第五部分）。
    """
    env_path = path or os.path.join(project_root(), ".env")
    if not os.path.isfile(env_path):
        return False
    with open(env_path, "r", encoding="utf-8") as f:
        for raw in f:
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key, value = key.strip(), value.strip().strip('"').strip("'")
            if key:
                os.environ[key] = value
    return True
