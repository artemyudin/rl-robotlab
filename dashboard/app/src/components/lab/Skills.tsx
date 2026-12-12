// Skills tab on the Lab page: list skills/<name>/SKILL.md, preview/edit/diff them,
// inspect bench/*.yaml cases, and jump to skill A/B experiments.
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useNavigate } from '@tanstack/react-router';
import { CheckCircle2, ChevronDown, ChevronRight, Eye, FileDiff, FileText, Pencil, RotateCcw, Save, Search, TriangleAlert } from 'lucide-react';
import { useEffect, useState } from 'react';
import { experimentsApi, keys, skillsApi, type SkillDetail, type SkillSummary } from '../../lib/api';
import { cn, formatNumber, timeAgo } from '../../lib/utils';
import { Markdown } from '../agent/Markdown';
import { CodeEditor } from '../CodeEditor';
import { useUnsavedGuard } from '../design/DesignBits';
import { DiffView } from '../DiffView';
import { confirmDialog, toast } from '../feedback';
import { Badge, Button, Card, CardHeader, Empty, Input, Spinner } from '../ui';
import { ExperimentStatusBadge } from './Experiments';

export function SkillsPanel({ selected }: { selected?: string }) {
  const navigate = useNavigate();
  const [q, setQ] = useState('');
  const list = useQuery({ queryKey: keys.skills, queryFn: skillsApi.list, refetchInterval: 30_000 });
  const skills = list.data?.skills ?? [];
  const needle = q.trim().toLowerCase();
  const shown = needle
    ? skills.filter((s) => `${s.name} ${s.description}`.toLowerCase().includes(needle))
    : skills;

  const activeName = selected && skills.some((s) => s.name === selected)
    ? selected
    : skills[0]?.name;

  const pick = (name: string) => navigate({ to: '/lab', search: { tab: 'skills', skill: name }, replace: true });

  if (list.isLoading) return <div className="grid place-items-center py-12"><Spinner /></div>;
  if (list.error) return <Empty title="Couldn't load skills">{(list.error as Error).message}</Empty>;
  if (!skills.length) {
    return (
      <Empty title="No skills found">
        {list.data?.issues[0] ?? 'No skills/<name>/SKILL.md files were found.'}
      </Empty>
    );
  }

  return (
    <div className="grid gap-4 lg:grid-cols-[20rem_minmax(0,1fr)]">
      <Card className="flex max-h-[75vh] flex-col overflow-hidden">
        <div className="flex flex-col gap-2 border-b p-3">
          <div className="relative">
            <Search className="pointer-events-none absolute left-2.5 top-2.5 h-4 w-4 text-muted-foreground" />
            <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Filter skills…" className="w-full pl-8" />
          </div>
          <div className="flex items-center justify-between text-xs text-muted-foreground">
            <span>{skills.length} skill{skills.length === 1 ? '' : 's'}</span>
            {list.data?.sync_ok ? (
              <span className="inline-flex items-center gap-1 text-emerald-700 dark:text-emerald-300">
                <CheckCircle2 className="h-3.5 w-3.5" /> rules synced
              </span>
            ) : (
              <span className="inline-flex items-center gap-1 text-amber-700 dark:text-amber-300" title={list.data?.issues.join('\n')}>
                <TriangleAlert className="h-3.5 w-3.5" /> rules out of sync
              </span>
            )}
          </div>
        </div>
        <div className="min-h-0 flex-1 divide-y overflow-y-auto">
          {!shown.length ? (
            <p className="p-4 text-sm text-muted-foreground">Nothing matches.</p>
          ) : (
            shown.map((s) => (
              <SkillListItem key={s.name} skill={s} active={s.name === activeName} onSelect={() => pick(s.name)} />
            ))
          )}
        </div>
      </Card>

      <div className="min-w-0">
        {activeName ? <SkillDetailPane name={activeName} /> : <Empty title="Pick a skill" />}
      </div>
    </div>
  );
}

function SkillListItem({ skill, active, onSelect }: { skill: SkillSummary; active: boolean; onSelect: () => void }) {
  return (
    <button
      type="button"
      onClick={onSelect}
      className={cn(
        'block w-full cursor-pointer px-3 py-2.5 text-left transition-colors hover:bg-muted/60',
        active && 'bg-muted',
      )}
    >
      <div className="flex items-center gap-1.5">
        <span className="min-w-0 flex-1 truncate text-sm font-medium">{skill.name}</span>
        {skill.ok ? (
          <Badge tone="green" className="px-1.5 py-0 text-[10px]">ok</Badge>
        ) : (
          <Badge tone="amber" className="px-1.5 py-0 text-[10px]">{skill.issues.length} issue{skill.issues.length === 1 ? '' : 's'}</Badge>
        )}
      </div>
      <div className="mt-1 flex items-center gap-2 text-[11px] text-muted-foreground">
        <span>{skill.cases_count} bench case{skill.cases_count === 1 ? '' : 's'}</span>
        <span>·</span>
        <span>{skill.lines} lines</span>
      </div>
      {skill.description && <p className="mt-1 line-clamp-2 text-xs text-muted-foreground">{skill.description}</p>}
    </button>
  );
}

function SkillDetailPane({ name }: { name: string }) {
  const detail = useQuery({ queryKey: keys.skill(name), queryFn: () => skillsApi.get(name) });
  if (detail.isLoading) return <div className="grid place-items-center py-20"><Spinner /></div>;
  if (detail.error || !detail.data) {
    return <Empty title={`Couldn't load ${name}`}>{(detail.error as Error)?.message}</Empty>;
  }
  return <SkillEditor key={name} skill={detail.data} />;
}

function SkillEditor({ skill }: { skill: SkillDetail }) {
  const qc = useQueryClient();
  const [saved, setSaved] = useState(skill.text);
  const [text, setText] = useState(skill.text);
  const [mode, setMode] = useState<'preview' | 'edit' | 'diff'>('preview');
  const [saving, setSaving] = useState(false);

  const dirty = text !== saved;
  const { leave: _leave } = useUnsavedGuard(dirty);

  useEffect(() => {
    if (!dirty && skill.text !== saved) {
      setSaved(skill.text);
      setText(skill.text);
    }
  }, [skill.text]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (!dirty && mode === 'diff') setMode('preview');
  }, [dirty, mode]);

  const frontValid = /^---\n[\s\S]*?\n---/.test(text.replace(/\r\n/g, '\n'));
  const previewBody = text.replace(/\r\n/g, '\n').replace(/^---\n[\s\S]*?\n---\n*/, '');

  const save = async () => {
    setSaving(true);
    try {
      const res = await skillsApi.save(skill.name, text);
      setSaved(res.skill.text);
      setText(res.skill.text);
      await Promise.all([
        qc.invalidateQueries({ queryKey: keys.skills }),
        qc.invalidateQueries({ queryKey: keys.skill(skill.name) }),
      ]);
      toast('success', res.synced_mdc ? `Saved ${skill.path} and synced skills.mdc.` : `Saved ${skill.path}.`);
    } catch (e) {
      toast('error', (e as Error).message);
    } finally {
      setSaving(false);
    }
  };

  const revert = async () => {
    if (!dirty) return;
    const ok = await confirmDialog({
      title: 'Discard edits?',
      message: `Revert ${skill.path} back to the saved version on disk?`,
      confirmLabel: 'Discard',
      danger: true,
    });
    if (ok) {
      setText(saved);
      if (mode === 'diff') setMode('edit');
    }
  };

  return (
    <div className="flex flex-col gap-4">
      <Card>
        <div className="flex flex-wrap items-start justify-between gap-3 border-b p-4">
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-lg font-semibold tracking-tight">{skill.name}</h2>
              {skill.ok ? (
                <Badge tone="green">valid</Badge>
              ) : (
                <Badge tone="amber">{skill.issues.length} issue{skill.issues.length === 1 ? '' : 's'}</Badge>
              )}
              {dirty && <Badge tone="violet">unsaved edits</Badge>}
            </div>
            <p className="mt-0.5 font-mono text-xs text-muted-foreground">
              {skill.path} · {text.split('\n').length} lines{skill.updated_at ? ` · updated ${timeAgo(skill.updated_at)}` : ''}
            </p>
            {skill.description && <p className="mt-2 text-sm text-muted-foreground">{skill.description}</p>}
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {dirty && (
              <Button size="sm" variant="outline" onClick={revert} disabled={saving}>
                <RotateCcw className="h-3.5 w-3.5" /> Revert
              </Button>
            )}
            <Button size="sm" variant="primary" onClick={save} disabled={!dirty || saving || !frontValid}>
              <Save className="h-3.5 w-3.5" /> {saving ? 'Saving…' : 'Save'}
            </Button>
          </div>
        </div>

        {!skill.ok && (
          <div className="border-b border-amber-500/30 bg-amber-500/8 px-4 py-2.5 text-xs text-amber-800 dark:text-amber-200">
            <p className="font-medium">Static checks</p>
            <ul className="mt-1 list-disc space-y-0.5 pl-4">
              {skill.issues.map((iss, i) => <li key={i}>{iss}</li>)}
            </ul>
          </div>
        )}

        <div className="flex items-center justify-between gap-2 border-b bg-muted/30 px-4 py-2">
          <div className="flex items-center gap-1">
            <ModeButton active={mode === 'preview'} onClick={() => setMode('preview')} icon={Eye} label="Preview" />
            <ModeButton active={mode === 'edit'} onClick={() => setMode('edit')} icon={Pencil} label="Edit SKILL.md" />
            {dirty && <ModeButton active={mode === 'diff'} onClick={() => setMode('diff')} icon={FileDiff} label="Diff" />}
          </div>
          {mode === 'edit' && !frontValid && (
            <span className="text-xs text-rose-600 dark:text-rose-400">Keep YAML front matter (`--- ... ---`) at the top.</span>
          )}
        </div>

        <div className="p-4">
          {mode === 'preview' ? (
            <div className="max-h-[60vh] overflow-y-auto pr-1">
              <Markdown text={previewBody} />
            </div>
          ) : mode === 'diff' ? (
            <DiffView a={saved} b={text} context={4} className="max-h-[60vh]" />
          ) : (
            <CodeEditor
              value={text}
              onChange={setText}
              language="markdown"
              className="h-[60vh] max-h-[60vh]"
            />
          )}
        </div>
      </Card>

      <BenchCasesCard skill={skill} />
      <SkillExperimentsCard skillName={skill.name} />
    </div>
  );
}

function ModeButton({ active, onClick, icon: Icon, label }: {
  active: boolean; onClick: () => void; icon: typeof Eye; label: string;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={cn(
        'inline-flex cursor-pointer items-center gap-1.5 rounded-md px-2.5 py-1 text-xs font-medium transition-colors',
        active ? 'bg-card text-foreground shadow-sm ring-1 ring-border' : 'text-muted-foreground hover:text-foreground',
      )}
    >
      <Icon className="h-3.5 w-3.5" /> {label}
    </button>
  );
}

function BenchCasesCard({ skill }: { skill: SkillDetail }) {
  const [openFile, setOpenFile] = useState<string | null>(null);
  return (
    <Card>
      <CardHeader
        title="Bench cases"
        description={`Dry-run evaluation cases in skills/${skill.name}/bench/ used by skill_bench A/B tests.`}
      />
      <div className="mt-3 divide-y border-t">
        {!skill.cases.length ? (
          <p className="p-4 text-xs text-muted-foreground">No bench cases defined yet.</p>
        ) : (
          skill.cases.map((c) => {
            const expanded = openFile === c.file;
            return (
              <div key={c.file} className="px-4 py-3">
                <div className="flex items-start justify-between gap-3">
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <FileText className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
                      <span className="font-mono text-xs font-medium">{c.case_name ?? c.file}</span>
                      <span className="font-mono text-[11px] text-muted-foreground">{c.file}</span>
                      {c.issues.length > 0 && <Badge tone="amber">{c.issues.length} issue</Badge>}
                    </div>
                    {c.request && <p className="mt-1 text-xs text-muted-foreground">{c.request}</p>}
                  </div>
                  <button
                    type="button"
                    onClick={() => setOpenFile(expanded ? null : c.file)}
                    className="inline-flex shrink-0 cursor-pointer items-center gap-1 text-xs text-muted-foreground hover:text-foreground"
                  >
                    {expanded ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
                    {expanded ? 'Hide YAML' : 'View YAML'}
                  </button>
                </div>
                {expanded && (
                  <pre className="mt-2 max-h-72 overflow-auto rounded-md border bg-muted/40 p-3 font-mono text-[11px] leading-relaxed">
                    {c.yaml}
                  </pre>
                )}
              </div>
            );
          })
        )}
      </div>
    </Card>
  );
}

function SkillExperimentsCard({ skillName }: { skillName: string }) {
  const q = useQuery({
    queryKey: keys.experiments({ robot: 'assistant', limit: 30 }),
    queryFn: () => experimentsApi.list({ robot: 'assistant', limit: 30 }),
  });
  const targetGym = `skill:${skillName}`;
  const runs = (q.data?.items ?? []).filter((e) => e.gym_id === targetGym);
  return (
    <Card>
      <CardHeader
        title="Skill A/B experiments"
        description={`Experiments evaluating edits to ${targetGym}.`}
      />
      <div className="mt-3 divide-y border-t">
        {q.isLoading ? (
          <div className="grid place-items-center py-6"><Spinner /></div>
        ) : !runs.length ? (
          <p className="p-4 text-xs text-muted-foreground">No A/B experiments recorded for this skill yet.</p>
        ) : (
          runs.map((e) => (
            <Link
              key={e.id}
              to="/lab/experiments/$experimentId"
              params={{ experimentId: e.id }}
              className="flex flex-wrap items-center justify-between gap-3 px-4 py-2.5 text-sm hover:bg-muted/40"
            >
              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-2">
                  <span className="truncate font-medium">{e.title || e.id}</span>
                  <ExperimentStatusBadge status={e.status} />
                </div>
                <p className="truncate text-xs text-muted-foreground">
                  {e.arms.join(' vs ')} · {formatNumber(e.budget ?? 0, 0)} case(s) · {e.decision?.reason ?? e.waiting ?? '—'}
                </p>
              </div>
              <span className="shrink-0 text-xs text-muted-foreground">{timeAgo(e.created_at)}</span>
            </Link>
          ))
        )}
      </div>
    </Card>
  );
}
