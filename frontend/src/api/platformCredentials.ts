import { httpDelete, httpGet, httpPost } from './client';
import type { ApiContext } from './client';

export interface AppCredentialView {
  configured: boolean;
  platform?: string;
  mode?: string;
  partner_id?: string;
  app_secret_masked?: string;
  has_secret?: boolean;
  status?: string;
  oauth_callback_uri?: string | null;
  encryption_key_version?: number;
}

export interface AppCredentialInput {
  partner_id: string;
  app_secret: string;
  mode?: string;
  oauth_callback_uri?: string | null;
}

const base = (platform: string) => `/api/v1/platforms/${platform}/app-credentials`;

export function getAppCredential(ctx: ApiContext, platform = 'shopee'): Promise<AppCredentialView> {
  return httpGet<AppCredentialView>(ctx, base(platform));
}

export function saveAppCredential(
  ctx: ApiContext,
  platform: string,
  body: AppCredentialInput,
): Promise<AppCredentialView> {
  return httpPost<AppCredentialView>(ctx, base(platform), body);
}

export function testAppCredential(ctx: ApiContext, platform = 'shopee'): Promise<Record<string, unknown>> {
  return httpPost<Record<string, unknown>>(ctx, `${base(platform)}/test`);
}

export function deleteAppCredential(ctx: ApiContext, platform = 'shopee'): Promise<{ deleted: boolean }> {
  return httpDelete<{ deleted: boolean }>(ctx, base(platform));
}
