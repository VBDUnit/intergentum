# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Постоянные заголовки (`StaticHeaders`): заголовки записи конфига как есть (в чужом файле они и так открыты — модуль
их только читает) плюс токен из секретного поля настроек модуля `[auth.<сервер>]` (`token` — секрет: значение держит
ядро в защищённых настройках, в файле — пусто). Токен уходит заголовком `header` со схемой `scheme`
(по умолчанию `Authorization: Bearer <токен>`); заголовок с тем же именем из конфига токен перекрывает."""
from modules.mcp_tools.auth.base import Authorizer

SECTION = 'auth'


class StaticHeaders(Authorizer):
    name = 'static'

    def entry(self):
        return self.settings.auth.get(self.server.name)

    async def headers_async(self):
        headers = self.server.headers_dict()
        entry = self.entry()
        if entry is None:
            return headers
        found, token = await self.ctx.kernel_get_settings_secret_async((SECTION, self.server.name, 'token'))
        if found and isinstance(token, str) and token:
            value = f'{entry.scheme} {token}' if entry.scheme else token
            headers = {name: item for name, item in headers.items() if name.lower() != entry.header.lower()}
            headers[entry.header] = value
        return headers


def authorizer_for(ctx, server, settings):
    """Способ авторизации сервера: OAuth — если включён для него в настройках (`[oauth.<сервер>]`), иначе постоянные
    заголовки (без заголовков — пустой набор)."""
    from modules.mcp_tools.auth import oauth
    if oauth.enabled_for(server, settings):
        return oauth.OAuthAuthorizer(ctx, server, settings)
    return StaticHeaders(ctx, server, settings)
