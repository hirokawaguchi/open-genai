import type { ShownMessage } from 'genai-web';
import { AssistantMessage } from '@/features/chat/components/AssistantMessage';
import { UserMessage } from '@/features/chat/components/UserMessage';

type Props = {
  idx?: number;
  chatContent: ShownMessage;
  chatId?: string;
  loading?: boolean;
  allowRetry?: boolean;
  retryGeneration?: () => void;
  onOpenLink?: (url: string) => void;
};

export const ChatMessage = ({ chatContent, onOpenLink, ...rest }: Props) => {
  if (chatContent.role === 'user') {
    return <UserMessage chatContent={chatContent} onOpenLink={onOpenLink} />;
  }

  if (chatContent.role === 'assistant') {
    return <AssistantMessage chatContent={chatContent} onOpenLink={onOpenLink} {...rest} />;
  }

  return null;
};
