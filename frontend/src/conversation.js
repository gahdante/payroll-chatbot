const KEY = 'pc_conversation';

// A conversa mostra salários: fica no sessionStorage, que o navegador apaga ao fechar a
// aba. Recarregar a página continua de onde estava.
const defaultStorage = () => window.sessionStorage;

export function loadConversation(getStorage = defaultStorage) {
  try {
    const { sessionId, messages } = JSON.parse(getStorage().getItem(KEY));
    return {
      sessionId,
      messages: messages.map((m) => ({ ...m, timestamp: new Date(m.timestamp) })),
    };
  } catch {
    return { sessionId: null, messages: [] }; // nada salvo, ou storage bloqueado
  }
}

export function saveConversation({ sessionId, messages }, getStorage = defaultStorage) {
  try {
    if (messages.length > 0) {
      getStorage().setItem(KEY, JSON.stringify({ sessionId, messages }));
    } else {
      getStorage().removeItem(KEY);
    }
  } catch {
    /* storage bloqueado ou cheio: a conversa segue só na tela */
  }
}
