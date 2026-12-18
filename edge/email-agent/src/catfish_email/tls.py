"""收发信用的 TLS 校验上下文。

为什么不直接用 ssl.create_default_context():
  Windows 上它只读「本机证书库里已经有的根证书」。而 Windows 的根证书是
  **按需下载**的 —— 只有浏览器等走系统校验接口的程序碰到时才会补装。
  Python 走 OpenSSL, 不会触发补装。于是像天翼企业邮箱 SMTP (证书链终止在
  "AAA Certificate Services") 这种, 浏览器打得开、收信也正常 (IMAP 链终止
  在另一个常见根), 发信却报 SSLCertVerificationError。

  truststore 让 Python 改用操作系统自己的校验 (Windows CryptoAPI), 缺的根会
  自动补装; 公司装的内网根证书 / 杀毒软件的 HTTPS 扫描根也一并认。校验强度
  不变 —— 只是换成系统那一套, 不是放宽。

Mac/Linux 维持原样 (系统 OpenSSL 证书包本来就全)。
"""

from __future__ import annotations

import logging
import ssl
import sys

logger = logging.getLogger("catfish_email.tls")


def client_context() -> ssl.SSLContext:
    """收信 (IMAP) 和发信 (SMTP) 共用的证书校验上下文。"""
    if sys.platform == "win32":
        try:
            import truststore
        except ImportError:
            logger.warning("truststore 未安装, 改用 Python 自带的证书校验")
        else:
            return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    return ssl.create_default_context()


def describe_error(error: BaseException) -> str:
    """把证书类错误翻成员工看得懂的一句; 其它错误只给类型名 (不带凭据)。"""
    if isinstance(error, ssl.SSLCertVerificationError):
        return (
            "SSLCertVerificationError — 服务器证书校验没通过。"
            "常见原因: 公司网络或杀毒软件拦截了加密连接, 或电脑缺少根证书"
        )
    return type(error).__name__
