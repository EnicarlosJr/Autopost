import {useCallback, useEffect, useState} from 'react';
import {Alert, Box, Button, Card, CardContent, Checkbox, Chip, Grid, LinearProgress, Stack, Typography} from '@mui/material';
import {api, apiError} from '../services/api';
import {captureInBrowser} from '../services/sender';
import {timeAgo} from '../labels';
import {Empty, Feedback, Loading} from './Feedback';
import {Meta} from './Ui';
import {BulkBar, SelectAll, eachItem, useConfirm, useSelection} from './Bulk';

export type GroupRow = {group: string; awaiting: number; ready: number; scheduled: number; paused: number; sending: number; sent_today: number;
  failed_today: number; stale: number; unavailable: number; campaign: number; next_at: string | null; last_sent_at: string | null;
  paused_group: boolean; max_per_day: number; gap_minutes: number; start_hour: number; end_hour: number; pending: number};
type Stale = {product_id: number; title: string; original_url: string; affiliate_url: string};

const when = (iso: string | null) => {
  if (!iso) return '';
  const d = new Date(iso);
  return d.getTime() <= Date.now() + 60000 ? 'agora' : d.toLocaleString('pt-BR', {weekday: 'short', hour: '2-digit', minute: '2-digit'});
};

/** Fila por grupo: o que espera em cada grupo, o próximo envio, o limite do dia e os preços velhos, com ações por grupo. */
export default function GroupQueue({onOpen}: {onOpen: (group: string, tab: string) => void}) {
  const [rows, setRows] = useState<GroupRow[] | null>(null), [error, setError] = useState(''), [notice, setNotice] = useState('');
  const [progress, setProgress] = useState<{done: number; total: number; group: string} | null>(null);
  const sel = useSelection(); const confirm = useConfirm();
  const load = useCallback(() => api.get<GroupRow[]>('/publications/groups').then(r => { setRows(r.data); setError(''); })
    .catch(e => setError(apiError(e, 'Não foi possível carregar os grupos.'))), []);
  useEffect(() => { load(); const t = setInterval(load, 15000); return () => clearInterval(t); }, [load]);
  const list = rows ?? [];
  const ids = list.map((_, i) => i);
  const chosen = list.filter((_, i) => sel.has(i));

  const post = async (kind: 'respace' | 'pause' | 'resume', targets: GroupRow[]) => {
    if (kind === 'pause' && !await confirm.ask(`Pausar ${targets.length} grupo(s)?`,
      'Nada novo entra nesses grupos (campanhas, ofertas copiadas) e o que esperava fica em Pausadas até você retomar.', 'Pausar grupos')) return;
    setError(''); setNotice('');
    let moved = 0;
    const r = await eachItem(targets, async g => { const {data} = await api.post(`/publications/groups/${kind}`, {group: g.group}); moved += data.moved ?? data.paused ?? data.resumed ?? 0; });
    setNotice(kind === 'respace' ? `${moved} publicação(ões) remarcada(s) na agenda dos grupos.`
      : kind === 'pause' ? `${moved} publicação(ões) em espera.` : `${moved} publicação(ões) de volta à fila.`);
    if (r.failed) setError(`${r.failed} grupo(s) falharam.`);
    sel.clear(); load();
  };

  // Relê no Chrome (pela extensão) os produtos com preço velho; esgotados vão para Falhas.
  const refreshPrices = async (targets: GroupRow[]) => {
    setError(''); setNotice('');
    let ok = 0, failed = 0, gone = 0;
    for (const g of targets) {
      let stale: Stale[];
      try { stale = (await api.get<Stale[]>('/publications/groups/stale', {params: {group: g.group, limit: 50}})).data; }
      catch (e) { setError(apiError(e, 'Não foi possível listar os produtos.')); continue; }
      for (let i = 0; i < stale.length; i++) {
        setProgress({done: i, total: stale.length, group: g.group});
        try {
          const data = await captureInBrowser(stale[i].original_url, stale[i].affiliate_url);
          await api.post(`/products/${stale[i].product_id}/browser-data`, data, {params: {queue_check: true}});
          if ((data as {available?: boolean}).available === false) gone++; else ok++;
        } catch { failed++; }
      }
    }
    setProgress(null);
    setNotice(`${ok} preço(s) atualizado(s).${gone ? ` ${gone} esgotado(s) foram para Falhas.` : ''}${failed ? ` ${failed} não abriram (o envio confere de novo).` : ''}`);
    sel.clear(); load();
  };

  return <Box>
    <Feedback error={error} notice={notice} onRetry={load} onClose={() => { setError(''); setNotice(''); }}/>
    {progress && <Box mb={2}><Typography variant="body2" mb={.5}>Conferindo preços de "{progress.group}": {progress.done} de {progress.total}…</Typography>
      <LinearProgress variant="determinate" value={progress.total ? progress.done / progress.total * 100 : 0}/></Box>}
    <Loading show={rows === null && !error}/>
    {rows?.length === 0 && <Empty text="Nenhum grupo com publicações ainda."/>}
    {list.length > 0 && <SelectAll total={list.length} selected={sel.count} onAll={() => sel.setAll(ids)} onNone={sel.clear}/>}
    <Grid container spacing={2} mt={0}>
      {list.map((g, i) => {
        const full = g.sent_today >= g.max_per_day;
        return <Grid item xs={12} md={6} lg={4} key={g.group}><Card variant="outlined" sx={{height: '100%', opacity: g.paused_group ? .7 : 1,
          borderColor: sel.has(i) ? 'primary.main' : undefined}}><CardContent>
          <Stack direction="row" alignItems="flex-start" gap={1}>
            <Checkbox checked={sel.has(i)} onChange={() => sel.toggle(i)} sx={{m: -1}} inputProps={{'aria-label': `Selecionar ${g.group}`}}/>
            <Box flex={1} minWidth={0}>
              <Stack direction="row" gap={1} alignItems="center" flexWrap="wrap">
                <Typography variant="h6" fontWeight={700} noWrap>{g.group}</Typography>
                {g.paused_group && <Chip size="small" label="Grupo pausado"/>}
              </Stack>
              <Typography variant="body2" color={full ? 'warning.main' : 'text.secondary'}>
                {g.sent_today} de {g.max_per_day} enviadas hoje{g.last_sent_at ? ` · última ${timeAgo(g.last_sent_at)}` : ''}</Typography>
              <LinearProgress variant="determinate" color={full ? 'warning' : 'primary'} value={Math.min(100, g.sent_today / Math.max(1, g.max_per_day) * 100)} sx={{my: 1, borderRadius: 1}}/>
              <Stack direction="row" gap={.75} flexWrap="wrap">
                {g.ready > 0 && <Chip size="small" color="success" label={`${g.ready} prontas`} onClick={() => onOpen(g.group, 'approved')}/>}
                {g.scheduled > 0 && <Chip size="small" color="info" label={`${g.scheduled} agendadas`} onClick={() => onOpen(g.group, 'scheduled')}/>}
                {g.awaiting > 0 && <Chip size="small" label={`${g.awaiting} aguardando aprovação`} onClick={() => onOpen(g.group, 'awaiting_approval')}/>}
                {g.paused > 0 && <Chip size="small" label={`${g.paused} pausadas`} onClick={() => onOpen(g.group, 'paused')}/>}
                {g.failed_today > 0 && <Chip size="small" color="error" label={`${g.failed_today} falha(s) hoje`} onClick={() => onOpen(g.group, 'failed')}/>}
                {g.pending === 0 && <Chip size="small" variant="outlined" label="Nada esperando"/>}
              </Stack>
              <Meta items={[g.next_at && `Próximo envio: ${when(g.next_at)}`, `Agenda ${g.start_hour}h às ${g.end_hour}h, a cada ${g.gap_minutes} min`,
                g.campaign > 0 && `${g.campaign} de campanha`]}/>
              {(g.stale > 0 || g.unavailable > 0) && <Alert severity={g.unavailable ? 'warning' : 'info'} sx={{mt: 1, py: 0}}>
                {g.stale > 0 && `${g.stale} com preço lido há mais de 15 min. `}{g.unavailable > 0 && `${g.unavailable} esgotado(s) ou pausado(s).`}</Alert>}
              <Stack direction="row" gap={1} mt={1.5} flexWrap="wrap">
                <Button size="small" variant="outlined" disabled={!g.ready && !g.scheduled} onClick={() => post('respace', [g])}>Reorganizar horários</Button>
                <Button size="small" disabled={!g.stale || progress !== null} onClick={() => refreshPrices([g])}>Atualizar preços</Button>
                {g.paused_group || g.paused > 0
                  ? <Button size="small" onClick={() => post('resume', [g])}>Retomar</Button>
                  : <Button size="small" color="warning" onClick={() => post('pause', [g])}>Pausar</Button>}
              </Stack>
            </Box>
          </Stack>
        </CardContent></Card></Grid>;
      })}
    </Grid>
    <Typography variant="caption" color="text.secondary" display="block" mt={2}>
      "Reorganizar horários" remarca o que espera (fora das campanhas) nos próximos horários livres da agenda do grupo, sem encavalar ofertas
      de origens diferentes. A extensão também confere sozinha o preço do que sai nos próximos 20 min.</Typography>
    <BulkBar count={sel.count} noun="grupo(s) selecionado(s)" onClear={sel.clear}>
      <Button size="small" variant="outlined" onClick={() => post('respace', chosen)}>Reorganizar horários</Button>
      <Button size="small" variant="outlined" disabled={progress !== null} onClick={() => refreshPrices(chosen)}>Atualizar preços</Button>
      <Button size="small" variant="outlined" onClick={() => post('pause', chosen)}>Pausar</Button>
      <Button size="small" variant="outlined" onClick={() => post('resume', chosen)}>Retomar</Button>
    </BulkBar>
    {confirm.dialog}
  </Box>;
}
