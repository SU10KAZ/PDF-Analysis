/**
 * «Примеры экспертов для ИИ-критика»: the switch `critic_context` (`ADR-0029` decision 3, `FORK-L3` stage B), as the administrator sees it.
 *
 * Its value is `{"enabled": boolean}` and every write is a journalled event with its author. While it is on, the AI critic of a run gets, for
 * each finding it checks, up to three past expert decisions on similar findings of the same section, as reference data. A value this code cannot
 * read is off, as the server reads it: nothing journalled means off.
 */

import type { PrecedentSettingList } from '@/shared/api';

export const CRITIC_CONTEXT_SETTING = 'critic_context';

export function criticContextEnabled(list: PrecedentSettingList | undefined): boolean {
  const current = list?.current.find((setting) => setting.setting_name === CRITIC_CONTEXT_SETTING);
  const value = current?.value as Record<string, unknown> | undefined;
  return value?.enabled === true;
}
