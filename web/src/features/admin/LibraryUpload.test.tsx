/**
 * Uploading documents, including Markdown.
 *
 * Reported as "I cannot upload .md files". The backend ingests Markdown
 * perfectly well — parser, service and HTTP route all verified — so the fault
 * was entirely in this panel: the dropzone said "Drop files here" while
 * implementing no drop handler, and the picker filtered on extensions alone.
 */

import { render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { http, HttpResponse } from 'msw'
import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
import userEvent from '@testing-library/user-event'
import { AdminShell, UPLOAD_EXTENSIONS, isSupportedUpload } from './AdminShell'
import { server } from '../../mocks/server'

beforeAll(() => server.listen({ onUnhandledRequest: 'error' }))
afterEach(() => server.resetHandlers())
afterAll(() => server.close())

function serve(onUpload?: () => void) {
  server.use(
    http.get('/api/admin/whoami', () =>
      HttpResponse.json({ username: 'admin', lgu_name: 'City of Butuan' }),
    ),
    http.get('/api/admin/documents', () => HttpResponse.json([])),
    http.get('/api/admin/jobs', () => HttpResponse.json([])),
    http.post('/api/admin/documents', () => {
      onUpload?.()
      return HttpResponse.json([
        {
          document_id: 1,
          job_id: 1,
          filename: 'Ord._9999-2026.md',
          ok: true,
          title: 'AN ORDINANCE',
          reference_no: '9999-2026',
          status: 'active',
          sections: 3,
          chunks: 7,
          needs_review: false,
          supersedes: [],
          demoted: [],
          error: null,
        },
      ])
    }),
  )
}

async function renderLibrary() {
  const user = userEvent.setup()
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <AdminShell />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  await screen.findByTestId('dropzone')
  return user
}

/** Drag-and-drop ignores `accept`, so this is how unsupported files arrive. */
function drop(files: File[]) {
  const zone = screen.getByTestId('dropzone')
  zone.dispatchEvent(
    Object.assign(new Event('drop', { bubbles: true, cancelable: true }), {
      dataTransfer: { files, items: [], types: ['Files'] },
    }),
  )
}

function md(name = 'Ord._9999-2026.md') {
  // Markdown files frequently arrive with an empty `type`, which is exactly why
  // the filter tests the extension rather than the MIME type.
  return new File(['Section 1. SHORT TITLE.'], name, { type: '' })
}

describe('isSupportedUpload', () => {
  it('accepts Markdown by extension, whatever the MIME type says', () => {
    expect(isSupportedUpload('Ord._6815-2023.md')).toBe(true)
    expect(isSupportedUpload('notes.markdown')).toBe(true)
  })

  it('accepts the other library formats', () => {
    for (const name of ['a.json', 'a.txt', 'a.csv', 'a.xlsx', 'a.xlsm', 'a.pdf']) {
      expect(isSupportedUpload(name)).toBe(true)
    }
  })

  it('is case-insensitive, because file systems are not', () => {
    expect(isSupportedUpload('ORD._6815-2023.MD')).toBe(true)
  })

  it('rejects what the library cannot parse', () => {
    expect(isSupportedUpload('report.docx')).toBe(false)
    expect(isSupportedUpload('archive.zip')).toBe(false)
  })
})

describe('Library upload', () => {
  it('lists Markdown among the accepted types on screen', async () => {
    serve()
    await renderLibrary()
    expect(screen.getByTestId('dropzone')).toHaveTextContent(/Markdown \(\.md\)/)
  })

  it('offers Markdown to the file picker by extension and MIME type', async () => {
    // Extensions alone are unreliable: some pickers grey out a .md file whose
    // type is empty or 'text/markdown'.
    serve()
    await renderLibrary()
    const accept = screen.getByLabelText('Upload documents').getAttribute('accept') ?? ''
    expect(accept).toContain('.md')
    expect(accept).toContain('text/markdown')
  })

  it('uploads a .md file chosen through the picker', async () => {
    const uploaded = vi.fn()
    serve(uploaded)
    const user = await renderLibrary()
    await user.upload(screen.getByLabelText('Upload documents'), md())
    await waitFor(() => expect(uploaded).toHaveBeenCalled())
    expect(await screen.findByTestId('upload-results')).toHaveTextContent('7 chunks')
  })

  it('uploads a .md file that is dropped on the dropzone', async () => {
    // The bug: the label promised this and no handler existed, so a dragged
    // file did nothing at all.
    const uploaded = vi.fn()
    serve(uploaded)
    await renderLibrary()
    const zone = screen.getByTestId('dropzone')
    const file = md()
    const dataTransfer = { files: [file], items: [], types: ['Files'] }
    zone.dispatchEvent(
      Object.assign(new Event('drop', { bubbles: true, cancelable: true }), { dataTransfer }),
    )
    await waitFor(() => expect(uploaded).toHaveBeenCalled())
  })

  it('highlights the dropzone while a file is over it', async () => {
    serve()
    await renderLibrary()
    const zone = screen.getByTestId('dropzone')
    zone.dispatchEvent(
      Object.assign(new Event('dragover', { bubbles: true, cancelable: true }), {
        dataTransfer: { files: [], items: [], types: ['Files'] },
      }),
    )
    await waitFor(() => expect(zone).toHaveAttribute('data-dragging', 'true'))
    expect(zone).toHaveTextContent('Release to upload')
  })

  it('names an unsupported dropped file instead of losing it silently', async () => {
    // Tested through the drop path deliberately: `accept` filters the *picker*,
    // but a drag-and-drop bypasses it entirely, so the client-side filter is
    // the only thing standing between a .docx and a confusing failure.
    serve()
    await renderLibrary()
    drop([new File(['x'], 'report.docx', { type: '' })])
    const alert = await screen.findByTestId('rejected-files')
    expect(alert).toHaveTextContent('report.docx')
    expect(alert).toHaveTextContent('.md')
  })

  it('uploads the supported files and reports only the rejected ones', async () => {
    const uploaded = vi.fn()
    serve(uploaded)
    await renderLibrary()
    drop([md(), new File(['x'], 'notes.docx', { type: '' })])
    await waitFor(() => expect(uploaded).toHaveBeenCalled())
    expect(await screen.findByTestId('rejected-files')).toHaveTextContent('notes.docx')
  })

  it('exports the accepted extensions so label, picker and filter cannot drift', () => {
    expect(UPLOAD_EXTENSIONS).toContain('.md')
    expect(UPLOAD_EXTENSIONS).toContain('.markdown')
  })

  it('shows the progress card while the upload is in flight', async () => {
    // The reported bug: the card never appeared, because polling only started
    // once a running job was already visible — and it never became visible.
    let release: (value: unknown) => void = () => {}
    server.use(
      http.get('/api/admin/whoami', () =>
        HttpResponse.json({ username: 'admin', lgu_name: 'City of Butuan' }),
      ),
      http.get('/api/admin/documents', () => HttpResponse.json([])),
      http.get('/api/admin/jobs', () =>
        HttpResponse.json([
          {
            id: 9,
            filename: 'Ord._7038-2023.md',
            state: 'embedding',
            stage_detail: 'Embedding chunk 16 of 44',
            progress: 0.71,
            items_done: 16,
            items_total: 44,
            error: null,
            document_id: null,
            created_at: '2026-08-09T09:00:00Z',
          },
        ]),
      ),
      http.post('/api/admin/documents', async () => {
        await new Promise((resolve) => {
          release = resolve
        })
        return HttpResponse.json([])
      }),
    )
    const user = await renderLibrary()
    await user.upload(screen.getByLabelText('Upload documents'), md())

    const card = await screen.findByTestId('live-progress')
    expect(card).toHaveTextContent('71%')
    expect(card).toHaveTextContent('Embedding chunk 16 of 44')
    expect(card).toHaveTextContent('16 / 44')
    release(undefined)
  })
})
