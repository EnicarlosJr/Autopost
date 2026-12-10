// Ofertas do dia: o radar roda as buscas de todos os nichos sozinho e mostra as ofertas com o termômetro de preço
// (menor preço em 30 dias, abaixo da média, desconto de vitrine) e o que mudou desde ontem.
import {useCallback, useEffect, useMemo, useState} from 'react';
import {Link, useLocation, useNavigate, useSearchParams} from 'react-router-dom';
import {Alert, Box, Button, Card, Checkbox, Chip, Collapse, Dialog, DialogActions, DialogContent, DialogTitle, FormControlLabel, LinearProgress,
  MenuItem, Stack, Switch, TextField, ToggleButton, ToggleButtonGroup, Tooltip, Typography} from '@mui/material';
import {api, apiError} from '../services/api';
import {runSearches} from '../services/sender';
import type {Campaign} from '../types/campaign';
import type {Niche} from '../types/catalog';
import type {GroupSchedule} from '../types/search';
import {Empty, Feedback, Loading} from '../components/Feedback';
import {Meta, PageHeader, PaymentNote, PriceTag} from '../components/Ui';
import {BulkBar, SelectAll, useSelection} from '../components/Bulk';
import {tokens} from '../theme';

type Verdict = 'lowest' | 'below_avg' | 'normal' | 'fake_discount' | 'short_history';
type Thermo = {low: number | null; high: number | null; avg: number | null; points: number; days: number; prev_day: number | null;
  prev_week: number | null; drop_day_pct: number; drop_week_pct: number; is_new: boolean; fake_from: boolean; verdict: Verdict; label: string; changes: string[]};
type RadarOffer = {listing_id: number; external_id: string; title: string; url: string; image_url: string; price: number | null;
  original_price: number | null; price_note: string; regular_price: number | null; discount_pct: number | null; rating: number | null;
  sold: number | null; official_store: boolean; fulfillment: boolean; free_shipping: boolean; seller: string; score: number; rank: number;
  niches: string[]; group_size: number; thermometer: Thermo; freshness?: string};
type Status = {date: string; total: number; waiting: number; done: number; failed: number};
type Settings = {enabled: boolean; start_hour: number; niche_ids: number[]; sources: string[]; trust: 'off' | 'basic' | 'high';
  last_run_date: string | null; status: Status};

const brl = (n: number) => n.toLocaleString('pt-BR', {style: 'currency', currency: 'BRL'});
const day = (iso: string) => new Date(iso + 'T12:00:00').toLocaleDateString('pt-BR', {day: '2-digit', month: '2-digit'});
const VERDICT: Record<Verdict, {label: string; color: 'success' | 'info' | 'default' | 'error'; hint: string}> = {
  lowest: {label: 'Menor preço em 30 dias', color: 'success', hint: 'O preço de hoje é o menor que o radar viu nos últimos 30 dias.'},
  below_avg: {label: 'Abaixo da média', color: 'info', hint: 'Pelo menos 5% abaixo da média dos últimos 30 dias.'},
  normal: {label: 'Preço normal', color: 'default', hint: 'Perto do que costuma custar.'},
  fake_discount: {label: 'Desconto de vitrine', color: 'error', hint: 'O "De" do anúncio é bem maior que qualquer preço visto em 30 dias: o desconto não é real.'},
  short_history: {label: 'Histórico curto', color: 'default', hint: 'Menos de 3 dias de leituras. O radar precisa de alguns dias para dizer se está barato.'},
};
const FILTERS: [string, string][] = [['all', 'Todas'], ['good', 'Boas de verdade'], ['dropped', 'Baixaram'], ['new', 'Novidades'], ['fake_discount', 'Desconto de vitrine']];

/** Régua do preço nos últimos 30 dias: menor, média e maior, com o preço de hoje marcado. */
function Thermometer({o}: {o: RadarOffer}) {
  const t = o.thermometer;
  if (t.low == null || t.high == null || o.price == null || t.points < 2) return null;
  const span = Math.max(0.01, t.high - t.low);
  const at = (v: number) => `${Math.min(100, Math.max(0, (v - t.low!) / span * 100))}%`;
  return <Box mt={1} maxWidth={420}>
    <Box sx={{position: 'relative', height: 8, borderRadius: 4, background: 'linear-gradient(90deg, #3DBE7A, #F2C94C 55%, #E5484D)'}}>
      {t.avg != null && <Box title="média" sx={{position: 'absolute', left: at(t.avg), top: -3, width: 2, height: 14, bgcolor: tokens.ink, opacity: .45}}/>}
      <Box sx={{position: 'absolute', left: at(o.price), top: -5, width: 18, height: 18, ml: '-9px', borderRadius: '50%', bgcolor: '#fff', border: `3px solid ${tokens.ink}`}}/>
    </Box>
    <Stack direction="row" justifyContent="space-between" flexWrap="wrap" columnGap={1.5} mt={.75}>
      <Typography fontSize={11.5} color="text.secondary">menor {brl(t.low)}</Typography>
      {t.avg != null && <Typography fontSize={11.5} color="text.secondary">média {brl(t.avg)}</Typography>}
      <Typography fontSize={11.5} color="text.secondary">maior {brl(t.high)}</Typography>
    </Stack>
    <Typography fontSize={11} color="text.secondary">{t.points} leitura(s) em {Math.max(1, Math.round(t.days))} dia(s)</Typography>
  </Box>;
}

function SettingsCard({niches, settings, onSaved, onError}: {niches: Niche[]; settings: Settings; onSaved: (s: Settings, m: string) => void; onError: (m: string) => void}) {
  const [s, setS] = useState(settings), [busy, setBusy] = useState(false), [open, setOpen] = useState(false);
  useEffect(() => setS(settings), [settings]);
  const save = async () => {
    setBusy(true);
    try { onSaved((await api.put<Settings>('/radar/settings', s)).data, s.enabled ? `Radar ligado: roda todo dia a partir das ${s.start_hour}h.` : 'Radar desligado.'); }
    catch (e) { onError(apiError(e, 'Não foi possível salvar o radar.')); }
    finally { setBusy(false); }
  };
  const toggleNiche = (id: number) => setS(v => ({...v, niche_ids: v.niche_ids.includes(id) ? v.niche_ids.filter(x => x !== id) : [...v.niche_ids, id]}));
  const toggleSource = (src: string) => setS(v => ({...v, sources: v.sources.includes(src) ? v.sources.filter(x => x !== src) : [...v.sources, src]}));
  const st = settings.status;
  return <Box mt={1.5}>
    <Stack direction="row" alignItems="center" gap={1} flexWrap="wrap">
      <Typography fontSize={13.5} color="text.secondary">
        {settings.enabled ? `Busca automática todo dia a partir das ${settings.start_hour}h.` : 'Busca automática diária desligada.'}
        {st.total ? ` Última: ${day(st.date)}, ${st.done} de ${st.total} concluídas${st.waiting ? `, ${st.waiting} na fila` : ''}${st.failed ? `, ${st.failed} com falha` : ''}.` : ''}
      </Typography>
      <Button size="small" onClick={() => setOpen(o => !o)} aria-expanded={open}>{open ? 'Fechar' : 'Ajustar'}</Button>
    </Stack>
    {st.waiting > 0 && <LinearProgress sx={{mt: 1}} variant={st.total ? 'determinate' : 'indeterminate'} value={st.total ? st.done * 100 / st.total : 0}/>}
    <Collapse in={open}>
      <Stack gap={2} mt={2}>
        <Stack direction={{xs: 'column', sm: 'row'}} gap={2} alignItems={{sm: 'center'}}>
          <FormControlLabel control={<Switch checked={s.enabled} onChange={e => setS({...s, enabled: e.target.checked})}/>} label="Rodar todo dia sozinho"/>
          <TextField select size="small" label="A partir de" value={s.start_hour} onChange={e => setS({...s, start_hour: Number(e.target.value)})} sx={{width: 140}}>
            {Array.from({length: 24}, (_, h) => <MenuItem key={h} value={h}>{String(h).padStart(2, '0')}:00</MenuItem>)}
          </TextField>
          <ToggleButtonGroup exclusive size="small" value={s.trust} onChange={(_, v) => v && setS({...s, trust: v})} sx={{'& .MuiToggleButton-root': {textTransform: 'none', px: 1.5}}}>
            <ToggleButton value="off">Sem filtro</ToggleButton><ToggleButton value="basic">Confiabilidade básica</ToggleButton><ToggleButton value="high">Alta</ToggleButton>
          </ToggleButtonGroup>
        </Stack>
        <Box>
          <Typography fontSize={14} fontWeight={600} mb={.5}>Fontes</Typography>
          <FormControlLabel control={<Checkbox checked={s.sources.includes('search')} onChange={() => toggleSource('search')}/>} label="Busca pelas palavras do nicho"/>
          <FormControlLabel control={<Checkbox checked={s.sources.includes('offers')} onChange={() => toggleSource('offers')}/>} label="Área de ofertas do ML, nas categorias do nicho"/>
        </Box>
        <Box>
          <Typography fontSize={14} fontWeight={600} mb={.5}>Nichos da busca automática {s.niche_ids.length ? `(${s.niche_ids.length} escolhidos)` : '(todos)'}</Typography>
          <Stack direction="row" gap={.75} flexWrap="wrap">
            {niches.map(n => { const on = s.niche_ids.includes(n.id);
              return <Chip key={n.id} clickable color={on ? 'primary' : 'default'} variant={on ? 'filled' : 'outlined'} label={`${on ? '✓ ' : ''}${n.name}`} onClick={() => toggleNiche(n.id)}/>; })}
            {!niches.length && <Typography fontSize={13} color="text.secondary">Nenhum nicho: crie em <Link to="/groups?tab=niches">Grupos e nichos</Link>.</Typography>}
          </Stack>
          <Typography fontSize={12} color="text.secondary" mt={.5}>Nenhum marcado = todos os nichos. Cada nicho leva cerca de 1 a 2 minutos por fonte; de madrugada, isso não atrapalha ninguém.</Typography>
        </Box>
        <Box><Button variant="contained" disabled={busy || !s.sources.length} onClick={save}>Salvar</Button></Box>
      </Stack>
    </Collapse>
  </Box>;
}

function AddDialog({listingIds, group, onClose, onDone, onError}: {listingIds: number[] | null; group?: GroupSchedule; onClose: () => void; onDone: (m: string, campaignId: number) => void; onError: (m: string) => void}) {
  const [campaigns, setCampaigns] = useState<Campaign[]>([]), [target, setTarget] = useState<number | ''>(''), [name, setName] = useState(''), [busy, setBusy] = useState(false);
  useEffect(() => {
    if (!listingIds) return;
    api.get<Campaign[]>('/campaigns', {params: {status: 'draft,scheduled,running,paused'}}).then(r => { setCampaigns(r.data); setTarget(r.data[0]?.id ?? ''); }).catch(() => setCampaigns([]));
    setName(`${group ? `${group.group_name} · ` : ''}Ofertas de ${new Date().toLocaleDateString('pt-BR', {day: '2-digit', month: '2-digit'})}`);
  }, [listingIds, group]);
  const add = async (create: boolean) => {
    if (!listingIds) return;
    setBusy(true);
    try {
      // Nova campanha a partir de um grupo já vem com o grupo e os nichos dele.
      const base = group ? {groups: [{group: group.group_name, limit: 0, categories: []}], niche_ids: group.niche_ids || []} : {};
      const id = create ? (await api.post<Campaign>('/campaigns', {name: name.trim() || 'Ofertas do dia', ...base})).data.id : Number(target);
      const r = await api.post<{added: number; skipped: number}>(`/campaigns/${id}/products`, {listing_ids: listingIds});
      onDone(`${r.data.added} oferta(s) adicionada(s)${r.data.skipped ? `, ${r.data.skipped} já estavam` : ''}.`, id);
    } catch (e) { onError(apiError(e, 'Não foi possível adicionar à campanha.')); }
    finally { setBusy(false); }
  };
  return <Dialog open={Boolean(listingIds)} onClose={onClose} maxWidth="xs" fullWidth>
    <DialogTitle>Adicionar {listingIds?.length} oferta(s) a uma campanha</DialogTitle>
    <DialogContent>
      <Stack gap={2} pt={1}>
        {campaigns.length > 0 && <>
          <TextField select label="Campanha" value={target} onChange={e => setTarget(Number(e.target.value))}>
            {campaigns.map(c => <MenuItem key={c.id} value={c.id}>{c.name}</MenuItem>)}
          </TextField>
          <Button variant="contained" disabled={busy || target === ''} onClick={() => add(false)}>Adicionar a esta campanha</Button>
          <Typography fontSize={13} color="text.secondary" textAlign="center">ou</Typography>
        </>}
        <TextField label="Nova campanha" value={name} onChange={e => setName(e.target.value)} helperText={group ? `Cria um rascunho já com o grupo ${group.group_name}; horários você define no assistente.` : 'Cria um rascunho; grupos e horários você define no assistente.'}/>
        <Button variant={campaigns.length ? 'outlined' : 'contained'} disabled={busy} onClick={() => add(true)}>Criar campanha com estas ofertas</Button>
      </Stack>
    </DialogContent>
    <DialogActions><Button onClick={onClose}>Cancelar</Button></DialogActions>
  </Dialog>;
}

export default function RadarPage() {
  const navigate = useNavigate(); const location = useLocation();
  const [params, setParams] = useSearchParams();
  const group = params.get('group') || '';
  const [groups, setGroups] = useState<GroupSchedule[]>([]), [running, setRunning] = useState(false);
  const [settings, setSettings] = useState<Settings | null>(null), [niches, setNiches] = useState<Niche[]>([]);
  const [offers, setOffers] = useState<RadarOffer[]>([]), [radarDate, setRadarDate] = useState(''), [loading, setLoading] = useState(true);
  const [error, setError] = useState(''), [notice, setNotice] = useState<string>((location.state as {notice?: string} | null)?.notice ?? '');
  const [filter, setFilter] = useState('all'), [niche, setNiche] = useState(''), [q, setQ] = useState('');
  const [adding, setAdding] = useState<number[] | null>(null), [lastCampaign, setLastCampaign] = useState<number | null>(null);
  const sel = useSelection();
  const load = useCallback(async () => {
    try {
      const [s, o] = await Promise.all([api.get<Settings>('/radar/settings'), api.get<RadarOffer[]>('/radar/offers', {params: group ? {group} : {}})]);
      setSettings(s.data); setOffers(o.data); setRadarDate(o.headers['x-radar-date'] || ''); setError('');
    } catch (e) { setError(apiError(e, 'Não foi possível carregar o radar.')); }
    finally { setLoading(false); }
  }, [group]);
  useEffect(() => { load(); }, [load]);
  useEffect(() => {
    api.get<Niche[]>('/niches').then(r => setNiches(r.data)).catch(() => {});
    api.get<GroupSchedule[]>('/group-schedules').then(r => setGroups(r.data.filter(g => g.active !== false))).catch(() => {});
  }, []);
  const chosen = groups.find(g => g.group_name === group);
  /** Busca agora: os nichos do grupo escolhido, ou todos os do radar. */
  const runNow = async () => {
    setRunning(true); setError('');
    try {
      const r = await api.post<{message: string; settings: Settings}>('/radar/run', group ? {group} : {});
      setSettings(r.data.settings); setNotice(r.data.message);
      runSearches().catch(() => null);          // pede para a extensão começar já
    } catch (e) { setError(apiError(e, 'Não foi possível buscar.')); }
    finally { setRunning(false); }
  };
  // Enquanto o radar roda, a lista se atualiza sozinha.
  const waiting = settings?.status.waiting ?? 0;
  useEffect(() => { if (!waiting) return; const t = window.setInterval(load, 15000); return () => window.clearInterval(t); }, [waiting, load]);

  const words = q.toLowerCase().split(/\s+/).filter(Boolean);
  const passes = (o: RadarOffer) => {
    const t = o.thermometer;
    if (niche && !o.niches.includes(niche)) return false;
    if (words.length && !words.every(w => o.title.toLowerCase().includes(w))) return false;
    if (filter === 'good') return t.verdict === 'lowest' || t.verdict === 'below_avg';
    if (filter === 'dropped') return t.drop_day_pct >= 3 || t.drop_week_pct >= 5;
    if (filter === 'new') return t.is_new;
    if (filter === 'fake_discount') return t.verdict === 'fake_discount';
    return true;
  };
  const shown = offers.filter(passes);
  const ids = shown.map(o => o.listing_id);
  const allNiches = useMemo(() => [...new Set(offers.flatMap(o => o.niches))].sort(), [offers]);
  const counts = useMemo(() => ({
    good: offers.filter(o => ['lowest', 'below_avg'].includes(o.thermometer.verdict)).length,
    dropped: offers.filter(o => o.thermometer.drop_day_pct >= 3 || o.thermometer.drop_week_pct >= 5).length,
    new: offers.filter(o => o.thermometer.is_new).length, fake_discount: offers.filter(o => o.thermometer.verdict === 'fake_discount').length,
  } as Record<string, number>), [offers]);
  const shortHistory = offers.length > 0 && offers.filter(o => o.thermometer.verdict === 'short_history').length > offers.length / 2;

  return <>
    <PageHeader title="Ofertas do dia" description={radarDate ? `Busca de ${day(radarDate)}: uma oferta por produto, das que mais valem a pena para as que menos, com o termômetro do preço.` : 'Busque nos nichos de um grupo de uma vez e veja se o preço está mesmo bom.'}/>
    <Feedback error={error} notice={notice} onRetry={load} onClose={() => { setError(''); setNotice(''); }}/>
    {lastCampaign && <Alert severity="success" sx={{mb: 2}} onClose={() => setLastCampaign(null)}
      action={<Button color="inherit" size="small" onClick={() => navigate(`/campaigns/${lastCampaign}/edit`)}>Abrir campanha</Button>}>
      Ofertas na campanha. Continue escolhendo aqui ou abra a campanha para definir grupos e horários.</Alert>}
    <Card sx={{p: 2.25, mb: 2}}>
      <Stack direction={{xs: 'column', md: 'row'}} gap={1.5} alignItems={{md: 'center'}} justifyContent="space-between">
        <Box minWidth={0}>
          <Typography fontWeight={700} mb={.75}>Para qual grupo?</Typography>
          <Stack direction="row" gap={.75} flexWrap="wrap">
            <Chip label="Todos" color={!group ? 'primary' : 'default'} variant={!group ? 'filled' : 'outlined'} onClick={() => setParams({})}/>
            {groups.map(g => { const on = g.group_name === group, n = (g.niche_ids || []).length;
              return <Chip key={g.group_name} label={`${g.group_name}${n ? ` · ${n} nicho${n > 1 ? 's' : ''}` : ''}`} color={on ? 'primary' : 'default'}
                variant={on ? 'filled' : 'outlined'} onClick={() => setParams({group: g.group_name})}/>; })}
          </Stack>
          {group && chosen && !(chosen.niche_ids || []).length && <Typography fontSize={13} color="warning.dark" mt={.75}>
            Este grupo ainda não tem nichos. <Link to="/groups">Escolher em Grupos e nichos</Link>.</Typography>}
        </Box>
        <Button variant="contained" sx={{flexShrink: 0}} disabled={running || Boolean(group && chosen && !(chosen.niche_ids || []).length)} onClick={runNow}>
          {running ? 'Buscando…' : group ? `Buscar ofertas de ${group}` : 'Buscar ofertas de todos os nichos'}</Button>
      </Stack>
      {settings && <SettingsCard niches={niches} settings={settings} onError={setError} onSaved={(s, m) => { setSettings(s); setNotice(m); load(); }}/>}
    </Card>
    {shortHistory && <Alert severity="info" sx={{mb: 2}}>O histórico ainda está curto. O termômetro fica confiável depois de 3 dias de radar; até lá, a ordem usa a nota da oferta e o que mudou desde ontem.</Alert>}
    <Stack direction={{xs: 'column', md: 'row'}} gap={1.5} mb={1} alignItems={{md: 'center'}}>
      <ToggleButtonGroup exclusive size="small" value={filter} onChange={(_, v) => v && setFilter(v)} sx={{flexWrap: 'wrap', '& .MuiToggleButton-root': {textTransform: 'none', px: 1.5}}}>
        {FILTERS.map(([v, l]) => <ToggleButton key={v} value={v}>{l}{v !== 'all' ? ` (${counts[v] ?? 0})` : ` (${offers.length})`}</ToggleButton>)}
      </ToggleButtonGroup>
      <TextField select size="small" label="Nicho" value={niche} onChange={e => setNiche(e.target.value)} sx={{minWidth: 180}}>
        <MenuItem value="">Todos</MenuItem>{allNiches.map(n => <MenuItem key={n} value={n}>{n}</MenuItem>)}
      </TextField>
      <TextField size="small" label="Buscar no título" value={q} onChange={e => setQ(e.target.value)}/>
    </Stack>
    <SelectAll total={ids.length} selected={ids.filter(id => sel.has(id)).length} onAll={() => sel.setAll([...new Set([...sel.ids, ...ids])])}
      onNone={() => sel.setAll(sel.ids.filter(id => !ids.includes(id)))}/>
    <Loading show={loading}/>
    {!loading && !offers.length && <Empty text={group ? `Nenhuma oferta dos nichos de ${group} ainda. Clique em Buscar ofertas, com o Chrome do Autopost aberto.` : 'Nenhuma oferta ainda. Clique em Buscar ofertas, com o Chrome do Autopost aberto.'}/>}
    {!loading && offers.length > 0 && !shown.length && <Empty text="Nenhuma oferta com esses filtros."/>}
    <Stack gap={1.25}>{shown.map(o => { const t = o.thermometer, v = VERDICT[t.verdict];
      return <Card key={o.listing_id} sx={{p: 1.75, opacity: t.verdict === 'fake_discount' ? .75 : 1}}>
        <Stack direction="row" gap={{xs: 1, sm: 1.5}}>
          <Checkbox checked={sel.has(o.listing_id)} onChange={() => sel.toggle(o.listing_id)} sx={{alignSelf: 'flex-start'}} inputProps={{'aria-label': `Selecionar ${o.title}`}}/>
          <Box component="img" src={o.image_url} alt="" referrerPolicy="no-referrer" sx={{width: {xs: 56, sm: 84}, height: {xs: 56, sm: 84}, objectFit: 'contain', borderRadius: 1.5, border: `1px solid ${tokens.line}`, bgcolor: '#fff', flexShrink: 0}}/>
          <Box flex={1} minWidth={0}>
            <Stack direction="row" gap={.75} flexWrap="wrap" mb={.5}>
              <Tooltip title={v.hint}><Chip size="small" color={v.color} variant={t.verdict === 'normal' || t.verdict === 'short_history' ? 'outlined' : 'filled'} label={v.label}/></Tooltip>
              {t.changes.filter(c => !c.startsWith('O "De"')).map(c => <Chip key={c} size="small" variant="outlined"
                color={c.startsWith('Baixou') ? 'success' : c.startsWith('Subiu') ? 'warning' : 'default'} label={c}/>)}
              {o.freshness && o.freshness !== 'Novo' && <Tooltip title="Aparece em muitas buscas ou já foi postado há pouco: perde posições.">
                <Chip size="small" variant="outlined" label={o.freshness}/></Tooltip>}
            </Stack>
            <Typography fontWeight={650} fontSize={14.5} sx={{display: '-webkit-box', WebkitLineClamp: 2, WebkitBoxOrient: 'vertical', overflow: 'hidden'}}>
              <a href={o.url} target="_blank" rel="noreferrer" style={{color: 'inherit'}}>{o.title}</a></Typography>
            <PriceTag price={o.price} original={o.original_price} note={o.price_note} size="sm"/>
            <PaymentNote note={o.price_note} regular={o.regular_price} price={o.price}/>
            {t.fake_from && <Typography fontSize={12.5} color="error.main">Atenção: {t.changes.find(c => c.startsWith('O "De"'))}. O desconto do anúncio não é real.</Typography>}
            <Thermometer o={o}/>
            <Box mt={.75}><Meta items={[o.niches.join(', '), o.rating != null && `nota ${String(o.rating).replace('.', ',')}`, o.sold != null && `${o.sold} vendidos`,
              o.official_store && 'loja oficial', o.fulfillment && 'Full', o.group_size > 1 && `+${o.group_size - 1} parecido(s)`]}/></Box>
            <Button size="small" variant="outlined" sx={{mt: 1, display: {xs: 'inline-flex', sm: 'none'}}} onClick={() => setAdding([o.listing_id])}>Adicionar à campanha</Button>
          </Box>
          <Button size="small" sx={{alignSelf: 'flex-start', display: {xs: 'none', sm: 'inline-flex'}}} onClick={() => setAdding([o.listing_id])}>Adicionar</Button>
        </Stack>
      </Card>; })}</Stack>
    <BulkBar count={sel.count} noun="oferta(s) selecionada(s)" onClear={sel.clear}>
      <Button variant="outlined" onClick={() => setAdding(sel.ids)}>Adicionar a uma campanha</Button>
    </BulkBar>
    <AddDialog listingIds={adding} group={chosen} onClose={() => setAdding(null)} onError={setError}
      onDone={(m, id) => { setAdding(null); sel.clear(); setNotice(m); setLastCampaign(id); }}/>
  </>;
}
