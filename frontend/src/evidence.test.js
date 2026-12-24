import { evidenceFile, evidenceSummary } from './evidence';

const record = { employee_id: 'E001', competency: '2025-05', net_pay: 8418.75 };

describe('evidenceSummary', () => {
  test.each([
    [{ sources: [record], total_records: 1 }, '1 registro'],
    [{ sources: [record, record], total_records: 2 }, '2 registros'],
    [{ sources: [record], total_records: 5000 }, '1 de 5.000 registros'],
    [{ sources: [{ url: 'https://a.test' }], query_type: 'web' }, '1 fonte'],
  ])('%j', (evidence, expected) => {
    expect(evidenceSummary(evidence)).toBe(expected);
  });
});

test('evidenceFile guarda a pergunta, a resposta e os registros', () => {
  const { name, text } = evidenceFile({
    question: 'Quanto a Ana recebeu em maio/2025?',
    content: 'Salário líquido: R$ 8.418,75',
    tool_used: 'rag',
    evidence: { sources: [record] },
    timestamp: new Date('2026-12-24T13:05:09.123Z'),
  });
  expect(name).toBe('evidencia-2026-12-24-13-05-09.json');
  const content = JSON.parse(text);
  expect(content.pergunta).toBe('Quanto a Ana recebeu em maio/2025?');
  expect(content.evidencia.sources[0].net_pay).toBe(8418.75);
});
