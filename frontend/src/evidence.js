/** Quantos itens a resposta usou: "1 registro", "3 fontes", "100 de 5.000 registros". */
export function evidenceSummary(evidence) {
  const shown = evidence.sources.length;
  const total = evidence.total_records ?? shown;
  const count = total > shown ? `${shown} de ${total.toLocaleString('pt-BR')}` : String(shown);
  const noun = evidence.query_type === 'web' ? 'fonte' : 'registro';
  return `${count} ${noun}${total === 1 ? '' : 's'}`;
}

/** Nome e conteúdo do JSON de evidência de uma resposta, com a pergunta que a gerou. */
export function evidenceFile(message) {
  const time = message.timestamp.toISOString();
  const content = {
    pergunta: message.question,
    resposta: message.content,
    ferramenta: message.tool_used,
    gerado_em: time,
    evidencia: message.evidence,
  };
  return {
    name: `evidencia-${time.slice(0, 19).replace(/[T:]/g, '-')}.json`,
    text: JSON.stringify(content, null, 2),
  };
}

export function downloadEvidence(message) {
  const { name, text } = evidenceFile(message);
  const url = URL.createObjectURL(new Blob([text], { type: 'application/json' }));
  const link = document.createElement('a');
  link.href = url;
  link.download = name;
  link.click();
  // Só depois de o navegador começar a baixar.
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
