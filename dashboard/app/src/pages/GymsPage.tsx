// Gym collection: catalog descriptions grouped by task, with Train for a runnable gym.
import { useQuery } from '@tanstack/react-query';
import { Link, useNavigate, useSearch } from '@tanstack/react-router';
import { useState } from 'react';
import { Modal } from '../components/Modal';
import { RobotBadge } from '../components/RunBits';
import { Badge, Button, Card, Empty, Input, Spinner } from '../components/ui';
import { api, keys, type GymCollectionItem } from '../lib/api';
import { robotName, useRobots, useSelectedRobot } from '../lib/robots';
import { cn } from '../lib/utils';

export interface GymsSearch { task?: string; status?: 'runnable' | 'listed'; q?: string; gym?: string }

export function GymsPage() {
  const search = useSearch({ strict: false }) as GymsSearch;
  const navigate = useNavigate();
  const [robot] = useSelectedRobot();
  const { data: robots } = useRobots();
  const [draft, setDraft] = useState(search.q ?? '');
  const query = { robot: robot || undefined, task: search.task, status: search.status, q: search.q };
  const collection = useQuery({
    queryKey: keys.gymCollection(query),
    queryFn: () => api.gymCollection(query),
  });

  const setSearch = (next: GymsSearch) => {
    navigate({
      to: '/gyms',
      search: {
        task: next.task,
        status: next.status,
        q: next.q,
        gym: next.gym,
      },
      replace: true,
    });
  };

  const tasks = collection.data?.tasks ?? [];
  const groups = collection.data?.groups ?? [];
  const openGym = search.gym
    ? groups.flatMap((group) => group.gyms).find((gym) => gym.id === search.gym || gym.catalog_id === search.gym)
    : undefined;
  const closeGym = () => setSearch({ ...search, gym: undefined });

  return (
    <div className="mx-auto flex max-w-7xl flex-col gap-6 p-4 sm:p-8">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">Gyms</h1>
        <p className="mt-1 max-w-3xl text-sm text-muted-foreground">
          Environments grouped by the task they train.
          {robot ? ` Showing gyms for ${robotName(robots, robot)}.` : ' Pick a robot in the sidebar to narrow the list.'}
          {' '}A published gym is a shared course: list the environment and the task here, then anyone can train on it once it is registered.
        </p>
      </div>

      <div className="flex flex-col gap-3">
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => setSearch({ ...search, status: undefined })}
            className={chip(!search.status)}
          >
            All
          </button>
          <button
            type="button"
            onClick={() => setSearch({ ...search, status: 'runnable' })}
            className={chip(search.status === 'runnable')}
          >
            Ready to train
          </button>
          <button
            type="button"
            onClick={() => setSearch({ ...search, status: 'listed' })}
            className={chip(search.status === 'listed')}
          >
            Listed
          </button>
          {collection.data && (
            <span className="text-xs text-muted-foreground">
              {collection.data.runnable} ready · {collection.data.listed} listed
            </span>
          )}
        </div>
        <div className="flex flex-wrap gap-2">
          <button type="button" onClick={() => setSearch({ ...search, task: undefined })} className={chip(!search.task)}>
            Every task
          </button>
          {tasks.map((t) => (
            <button
              key={t.id}
              type="button"
              onClick={() => setSearch({ ...search, task: t.id === search.task ? undefined : t.id })}
              className={chip(search.task === t.id)}
            >
              {t.label}
            </button>
          ))}
        </div>
        <form
          className="flex max-w-md gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            setSearch({ ...search, q: draft.trim() || undefined });
          }}
        >
          <Input
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            placeholder="Search gyms, environments, or contributors"
            aria-label="Search gyms"
          />
          <Button type="submit" variant="outline">Search</Button>
        </form>
      </div>

      {collection.error ? (
        <Empty title="Couldn't load the gym collection">{(collection.error as Error).message}</Empty>
      ) : collection.isLoading ? (
        <div className="grid place-items-center py-24"><Spinner /></div>
      ) : !groups.length ? (
        <Empty title="No gyms in this view">Clear a filter, or list a gym in the collection.</Empty>
      ) : (
        groups.map((group) => (
          <section key={group.id} className="flex flex-col gap-3">
            <div>
              <h2 className="text-sm font-semibold">{group.label}</h2>
              <p className="mt-0.5 text-xs text-muted-foreground">{group.description}</p>
            </div>
            <div className="grid gap-3 md:grid-cols-2">
              {group.gyms.map((gym) => (
                <GymCard key={gym.id} gym={gym} onOpen={() => setSearch({ ...search, gym: gym.id })} />
              ))}
            </div>
          </section>
        ))
      )}

      {openGym && (
        <Modal
          title={openGym.name}
          description={openGym.environment}
          onClose={closeGym}
          className="max-w-4xl"
        >
          {(openGym.images ?? []).length ? (
            <div className="grid gap-3 sm:grid-cols-2">
              {openGym.images.map((src) => (
                <figure key={src} className="overflow-hidden rounded-lg border bg-muted">
                  <img src={src} alt={`${openGym.name}: ${imageLabel(src)}`} className="w-full object-cover" />
                  <figcaption className="px-2 py-1.5 text-xs capitalize text-muted-foreground">{imageLabel(src)}</figcaption>
                </figure>
              ))}
            </div>
          ) : (
            <p className="text-sm text-muted-foreground">No stills are listed for this gym yet.</p>
          )}
          <p className="mt-4 text-sm">{openGym.objective}</p>
        </Modal>
      )}
    </div>
  );
}

function imageLabel(src: string) {
  try {
    const path = new URL(src, 'http://local').searchParams.get('path') || src;
    const base = path.split('/').pop() || path;
    return base.replace(/\.[^.]+$/, '').replace(/[-_]/g, ' ');
  } catch {
    return src;
  }
}

function chip(active: boolean) {
  return cn(
    'h-8 cursor-pointer rounded-lg border px-3 text-sm transition-colors',
    active ? 'border-primary bg-card font-medium shadow-sm' : 'bg-card text-muted-foreground hover:text-foreground',
  );
}

function GymCard({ gym, onOpen }: { gym: GymCollectionItem; onOpen: () => void }) {
  const trainRobot = gym.status === 'runnable' ? gym.robots[0] : undefined;
  const preview = (gym.images ?? [])[0];
  return (
    <Card
      className="flex cursor-pointer flex-col gap-3 p-4 transition-colors hover:border-primary/40"
      onClick={onOpen}
      onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onOpen(); } }}
      role="button"
      tabIndex={0}
      aria-label={`Open ${gym.name}`}
    >
      {preview && (
        <img src={preview} alt="" className="h-36 w-full rounded-lg object-cover" />
      )}
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <p className="font-medium">{gym.name}</p>
          <div className="mt-1 flex flex-wrap items-center gap-1.5">
            <Badge tone={gym.status === 'runnable' ? 'green' : 'amber'}>
              {gym.status === 'runnable' ? 'Ready' : 'Listed'}
            </Badge>
            {gym.robots.map((id) => <RobotBadge key={id} robot={id} />)}
          </div>
        </div>
        {trainRobot && gym.gym_id ? (
          <Link
            to="/runs/new"
            search={{ robot: trainRobot, gym: gym.gym_id }}
            onClick={(e) => e.stopPropagation()}
            className="inline-flex h-8 shrink-0 items-center rounded-md bg-primary px-3 text-xs font-medium text-primary-foreground hover:opacity-90"
          >
            Train
          </Link>
        ) : (
          <span className="shrink-0 text-xs text-muted-foreground">Import to train</span>
        )}
      </div>
      <div>
        <p className="text-xs font-medium uppercase tracking-wider text-muted-foreground">Environment</p>
        <p className="mt-1 text-sm">{gym.environment}</p>
      </div>
      <div>
        <p className="text-xs font-medium uppercase tracking-wider text-muted-foreground">Task</p>
        <p className="mt-1 text-sm">{gym.objective}</p>
      </div>
      <p className="text-xs text-muted-foreground">
        {[gym.contributor && `by ${gym.contributor}`, gym.license, gym.source].filter(Boolean).join(' · ')}
      </p>
    </Card>
  );
}