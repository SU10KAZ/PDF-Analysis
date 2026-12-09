/**
 * `FORK-L3` stage B: «Примеры экспертов для ИИ-критика» in «Прецеденты и векторы» on the advanced page — the switch `critic_context`.
 */

import { createElement } from 'react';
import type { ComponentType } from 'react';
import { describe, expect, it } from 'vitest';

import type { PrecedentSettingList } from '@/shared/api';
import { queryKeys } from '@/shared/api';
import { WorkersAdvancedPage } from '@/_pages/workers';
import type { WorkersAdvancedPageProps } from '@/_pages/workers';
import { precedentKeys } from '@/entities/decision-memory';
import { criticContextEnabled } from '@/_pages/workers/model/critic-context';
import { CriticContextSwitchView } from '@/_pages/workers/ui/critic-context-switch';

import { newClient, renderScreen } from '../screens/harness';
import { render } from '../review/fixtures';

const ACTOR = 'usr_01J9ZQ8K7NHVXW3T2R5M6P4Q8F';
const list = (value: unknown): PrecedentSettingList => ({
  current: [{ setting_name: 'critic_context', revision: 3, value: value as Record<string, never>, actor_user_uid: ACTOR, created_at: '2026-12-09T10:00:00Z' }],
  events: [],
});

describe('reading critic_context', () => {
  it('is on only when the latest value says enabled: true', () => {
    expect(criticContextEnabled(list({ enabled: true }))).toBe(true);
    expect(criticContextEnabled(list({ enabled: false }))).toBe(false);
    expect(criticContextEnabled(list({ enabled: 'yes' }))).toBe(false);
    expect(criticContextEnabled({ current: [], events: [] })).toBe(false);   // nothing journalled: off
    expect(criticContextEnabled(undefined)).toBe(false);
  });
});

describe('the view', () => {
  it('says the switch is off and offers to switch it on, with what it does and the limit of the pause', () => {
    const markup = render(createElement(CriticContextSwitchView, { enabled: false, pending: false, failure: null, onSet: () => {} }));
    expect(markup).toContain('data-critic-context="false"');
    expect(markup).toContain('Примеры экспертов для критика: выключены');
    expect(markup).toContain('data-critic-context-set="true"');
    expect(markup).toContain('Включить</button>');
    expect(markup).toContain('до трёх прошлых решений экспертов');
    expect(markup).toContain('data-critic-context-pause-note');
  });

  it('offers the way back when it is on, and holds the button while a write is pending', () => {
    const markup = render(createElement(CriticContextSwitchView, { enabled: true, pending: true, failure: null, onSet: () => {} }));
    expect(markup).toContain('Примеры экспертов для критика: включены');
    expect(markup).toContain('data-critic-context-set="false"');
    expect(markup).toMatch(/<button[^>]*disabled=""[^>]*>Выключить<\/button>/);
  });
});

describe('on the advanced page', () => {
  function page(roles: readonly string[]): string {
    const client = newClient();
    client.setQueryData(queryKeys.account.me(), { user_uid: ACTOR, roles, login: 'админ' });
    client.setQueryData(precedentKeys.settings(), list({ enabled: true }));
    return renderScreen(client, createElement(WorkersAdvancedPage as ComponentType<WorkersAdvancedPageProps>, { initialTab: 'precedents' }));
  }

  it('draws the switch above the sections for an administrator', () => {
    const markup = page(['admin']);
    expect(markup).toContain('data-critic-context="true"');
    expect(markup.indexOf('data-critic-context=')).toBeLessThan(markup.indexOf('Метки к отказу'));
  });

  it('draws nothing of it for an expert', () => {
    expect(page(['expert'])).not.toContain('data-critic-context');
  });
});
