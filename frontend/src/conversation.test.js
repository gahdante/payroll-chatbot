import { loadConversation, saveConversation } from './conversation';

const EMPTY = { sessionId: null, messages: [] };
const conversation = {
  sessionId: 'abc',
  messages: [{ id: '1', type: 'user', content: 'Oi', timestamp: new Date('2026-12-24T10:00:00Z') }],
};

beforeEach(() => window.sessionStorage.clear());

test('a conversa volta igual depois de recarregar a página', () => {
  saveConversation(conversation);
  expect(loadConversation()).toEqual(conversation);
});

test('nada fica no localStorage, que sobrevive ao fechamento da aba', () => {
  saveConversation(conversation);
  expect(window.localStorage).toHaveLength(0);
});

test('limpar a conversa apaga o que foi salvo', () => {
  saveConversation(conversation);
  saveConversation(EMPTY);
  expect(window.sessionStorage).toHaveLength(0);
  expect(loadConversation()).toEqual(EMPTY);
});

test.each(['', 'null', '{}', 'não é json'])('conteúdo estranho é ignorado: %j', (text) => {
  window.sessionStorage.setItem('pc_conversation', text);
  expect(loadConversation()).toEqual(EMPTY);
});

test('storage bloqueado não derruba a página', () => {
  const blocked = () => {
    throw new Error('SecurityError');
  };
  expect(loadConversation(blocked)).toEqual(EMPTY);
  expect(() => saveConversation(conversation, blocked)).not.toThrow();
});
