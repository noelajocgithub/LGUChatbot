import type { ChatAnswer, Source } from '../lib/api'

export const activeSource: Source = {
  label: 'S1',
  source_kind: 'chunk',
  data: null,
  dataset: null,
  valid_from: null,
  valid_until: null,
  text: 'Section 12. FEES. The business permit fee is five hundred pesos.',
  document_id: 1,
  title: 'An Ordinance on Business Permits',
  reference_no: '6815-2023',
  status: 'active',
  effective_date: '2023-02-03',
  effective_date_is_approximate: false,
  heading_path: 'CHAPTER I > ARTICLE I > Section 12',
  page: null,
}

export const supersededSource: Source = {
  ...activeSource,
  label: 'S2',
  text: 'The former sanitary permit rules required an annual inspection fee.',
  document_id: 2,
  title: 'An Ordinance on Sanitation (2010)',
  reference_no: '3623-2010',
  status: 'superseded',
  effective_date: '2010-06-25',
}

export const approximateSource: Source = {
  ...activeSource,
  label: 'S3',
  document_id: 3,
  reference_no: '7095-2024',
  effective_date: '2024-04-10',
  effective_date_is_approximate: true,
}

export const answerFixture: ChatAnswer = {
  answer: 'The business permit fee is five hundred pesos.',
  claims: [{ text: 'The business permit fee is five hundred pesos.', sources: ['S1'] }],
  sources: [activeSource],
  query_id: 'abc123def456',
  as_of: '2026-03-01',
  intent: 'factual_lookup',
  router_fallback: false,
  has_lapsed_sources: false,
}


export const catalogSource: Source = {
  label: 'C1',
  source_kind: 'catalog',
  text: 'New Business Permit Business Permits and Licensing Office',
  document_id: null,
  title: null,
  reference_no: null,
  status: null,
  effective_date: null,
  effective_date_is_approximate: false,
  heading_path: null,
  page: null,
  data: {
    name: 'New Business Permit',
    office: 'Business Permits and Licensing Office',
    fee: 'PHP 1,200.00',
    processing_time: '3 working days',
    requirements: 'DTI registration; Barangay clearance; Fire safety certificate',
  },
  dataset: "Citizen's Charter",
  valid_from: '2025-01-01',
  valid_until: null,
}

export const lapsedCatalogSource: Source = {
  ...catalogSource,
  label: 'C2',
  data: { name: 'COVID-19 Certificate Reprint', office: 'City Health Office', fee: 'Free' },
  valid_until: '2023-12-31',
}
