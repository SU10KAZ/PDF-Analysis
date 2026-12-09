'use client';

/** @jsxRuntime automatic */

/**
 * «Примеры экспертов для ИИ-критика» in «Прецеденты и векторы» on the advanced page (`FORK-L3` stage B; **administrator only**, the server decides
 * again): the switch `critic_context`, on or off, with what it does and its one limit (while «Векторы» are paused only a word-for-word repeat
 * of a past finding has a vector to search with). Every change is a journalled event with its author.
 */

import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';

import type { PrecedentSetting } from '@/shared/api';
import { appendPrecedentSetting } from '@/shared/api';
import { executionFailure } from '@/entities/execution';
import type { ExecutionFailure } from '@/entities/execution';
import { precedentKeys, usePrecedentSettings } from '@/entities/decision-memory';
import { useCommandKey } from '@/features/manage-executor-connection';
import { ErrorState, LoadingState } from '@/shared/ui';

import { CRITIC_CONTEXT_SETTING, criticContextEnabled } from '../model/critic-context';

export interface CriticContextSwitchViewProps {
  readonly enabled: boolean;
  readonly pending: boolean;
  readonly failure: ExecutionFailure | null;
  readonly onSet: (enabled: boolean) => void;
}

export function CriticContextSwitchView({ enabled, pending, failure, onSet }: CriticContextSwitchViewProps) {
  return (
    <section role="group" aria-label="Примеры экспертов для ИИ-критика" data-critic-context={String(enabled)}>
      <p className="am-form__hint">
        ИИ-критик проверяет каждое замечание прогона. Когда переключатель включён, к каждому замечанию он получает до трёх прошлых решений экспертов
        по похожим замечаниям того же раздела — как справку, а не как решение. Запрос критику становится длиннее, до 12 000 символов.
      </p>
      <p>
        <strong>Примеры экспертов для критика: {enabled ? 'включены' : 'выключены'}</strong>{' '}
        <button type="button" className="am-button am-button--quiet am-button--small" disabled={pending} data-critic-context-set={String(!enabled)}
          onClick={() => onSet(!enabled)}>
          {enabled ? 'Выключить' : 'Включить'}
        </button>
      </p>
      <p className="am-note" data-critic-context-pause-note="">
        Пока «Векторы» на паузе, примеры получают только замечания, слово в слово совпадающие с прошлыми.
      </p>
      {failure === null ? null : <ErrorState title="Настройка не изменена" detail={failure.detail} correlationId={failure.correlationId} />}
    </section>
  );
}

export function CriticContextSwitch() {
  const settings = usePrecedentSettings(true);
  const client = useQueryClient();
  const keys = useCommandKey();
  const [failure, setFailure] = useState<ExecutionFailure | null>(null);
  const write = useMutation<PrecedentSetting, unknown, { enabled: boolean; idempotencyKey: string }>({
    // The contract types `value` as an object with no members (the generator lost the shape); the value is the server's own switch.
    mutationFn: async ({ enabled, idempotencyKey }) =>
      (await appendPrecedentSetting({ body: { setting_name: CRITIC_CONTEXT_SETTING, value: { enabled } as unknown as Record<string, never> }, idempotencyKey })).data,
    retry: false,
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: precedentKeys.settings() });
    },
  });

  if (settings.isPending) return <LoadingState what="переключатель примеров для критика" />;
  if (settings.data === undefined) {
    const failed = executionFailure(settings.error, false);
    return <ErrorState title="Настройки прецедентов не прочитаны" detail={failed.detail} correlationId={failed.correlationId} onRetry={() => void settings.refetch()} />;
  }

  async function set(enabled: boolean) {
    setFailure(null);
    try {
      await write.mutateAsync({ enabled, idempotencyKey: keys.keyFor(`${CRITIC_CONTEXT_SETTING}:${String(enabled)}`) });
      keys.release();
    } catch (error) {
      const failed = executionFailure(error, true);
      if (failed.kind !== 'unknown_outcome') keys.release();
      setFailure(failed);
    }
  }

  return <CriticContextSwitchView enabled={criticContextEnabled(settings.data)} pending={write.isPending} failure={failure} onSet={(enabled) => void set(enabled)} />;
}
