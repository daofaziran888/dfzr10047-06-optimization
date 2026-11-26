import { request } from './client'

export type ConsoleRow = Record<string, any>
export type ConsoleResponse = Record<string, any>

async function parse<T>(response: Response): Promise<T> {
  return (await response.json()) as T
}

async function getJson<T>(path: string): Promise<T> {
  const response = await request(path)
  return parse<T>(response)
}

async function postJson<T>(path: string, body: Record<string, unknown> = {}): Promise<T> {
  const response = await request(path, {
    method: 'POST',
    body: JSON.stringify(body),
  })
  return parse<T>(response)
}

export const reparseConsoleApi = {
  ensureDemo: () => postJson<ConsoleResponse>('/api/reparse-console/ensure-demo'),
  console: (params: Record<string, string> = {}) => {
    const query = new URLSearchParams(params).toString()
    return getJson<ConsoleResponse>(`/api/reparse-console/console?${query}`)
  },
  receipt: (receiptNo: string) =>
    getJson<ConsoleResponse>(`/api/reparse-console/receipts/${encodeURIComponent(receiptNo)}`),
  submit: (body: Record<string, unknown>) =>
    postJson<{ ok: boolean; message: string; publication: ConsoleRow | null }>(
      '/api/reparse-console/publications',
      body,
    ),
  oldReceipt: (publicationNo: string, body: Record<string, unknown> = {}) =>
    postJson<{ ok: boolean; message: string; delivery: ConsoleRow | null }>(
      `/api/reparse-console/publications/${encodeURIComponent(publicationNo)}/old-receipt`,
      body,
    ),
  confirm: (publicationNo: string, interrupt: boolean) =>
    postJson<{ ok: boolean; message: string; publication: ConsoleRow | null }>(
      `/api/reparse-console/publications/${encodeURIComponent(publicationNo)}/confirm`,
      { interrupt },
    ),
  reconcile: (publicationNo: string) =>
    postJson<{ ok: boolean; message: string; publication: ConsoleRow | null }>(
      `/api/reparse-console/publications/${encodeURIComponent(publicationNo)}/reconcile`,
    ),
  resume: (publicationNo: string) =>
    postJson<{ ok: boolean; message: string; publication: ConsoleRow | null }>(
      `/api/reparse-console/publications/${encodeURIComponent(publicationNo)}/resume`,
    ),
  recoverRound: (roundNo: string) =>
    postJson<ConsoleResponse>(
      `/api/reparse-console/rounds/${encodeURIComponent(roundNo)}/recover`,
    ),
  claimNext: (roundNo?: string) =>
    postJson<{ ok: boolean; message: string; result: ConsoleRow | null }>(
      '/api/reparse-console/claim-next',
      roundNo ? { round_no: roundNo } : {},
    ),
}
