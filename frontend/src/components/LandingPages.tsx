import {useCallback, useEffect, useRef, useState} from 'react';
import {Alert, Box, Button, Card, CardContent, Checkbox, Chip, Dialog, DialogActions, DialogContent, DialogTitle, FormControlLabel, Grid,
  Link as MuiLink, MenuItem, Stack, Switch, Table, TableBody, TableCell, TableHead, TableRow, TextField, Typography} from '@mui/material';
import {api, apiError} from '../services/api';
import {Empty, Feedback, Loading} from './Feedback';
import {Meta} from './Ui';
import {BulkBar, SelectAll, eachItem, useConfirm, useSelection} from './Bulk';
import {GroupPicker} from './Fields';
import {DeleteIcon} from './Icons';

type Totals = {view: number; click: number; meta_ad_click: number; meta_sent: number; meta_error: number};
type Page = {id: number; slug: string; title: string; group_name: string; invite_url: string; pixel_id: string; has_capi_token: boolean;
  test_event_code: string; lead_event: string; active: boolean; url: string; files: {path: string; size: number}[]; last_7d: Totals};
type Draft = {id?: number; slug: string; title: string; group_name: string; invite_url: string; pixel_id: string; capi_token: string;
  test_event_code: string; lead_event: string; active: boolean; has_capi_token?: boolean};
type Stats = {days: number; totals: Totals; by_day: {day: string; view: number; click: number}[];
  by_source: {source: string; campaign: string; view: number; click: number}[]; meta_errors: string[]};

const EMPTY: Draft = {slug: '', title: '', group_name: '', invite_url: '', pixel_id: '', capi_token: '', test_event_code: '', lead_event: 'Lead', active: true};
const EVENTS: [string, string][] = [['Lead', 'Lead (recomendado)'], ['Contact', 'Contact'], ['CompleteRegistration', 'CompleteRegistration'],
  ['Subscribe', 'Subscribe'], ['SubmitApplication', 'SubmitApplication']];
const rate = (t: Totals) => t.view ? `${Math.round(t.click / t.view * 100)}%` : '–';
const mb = (bytes: number) => bytes > 1024 * 1024 ? `${(bytes / 1024 / 1024).toFixed(1)} MB` : `${Math.ceil(bytes / 1024)} KB`;

function PageDialog({draft, onClose, onSaved, onError}: {draft: Draft | null; onClose: () => void; onSaved: (text: string) => void; onError: (t: string) => void}) {
  const [value, setValue] = useState<Draft | null>(draft), [zip, setZip] = useState<File | null>(null), [busy, setBusy] = useState(false);
  useEffect(() => { setValue(draft); setZip(null); }, [draft]);
  if (!value) return null;
  const set = (patch: Partial<Draft>) => setValue({...value, ...patch});
  const save = async () => {
    setBusy(true);
    try {
      const {has_capi_token, id, ...body} = value; // eslint-disable-line @typescript-eslint/no-unused-vars
      const {data} = id ? await api.put<Page>(`/landing-pages/${id}`, body) : await api.post<Page>('/landing-pages', body);
      if (zip) {
        const form = new FormData(); form.append('file', zip);
        await api.post(`/landing-pages/${data.id}/files`, form);
      }
      onSaved(`Página "${data.title || data.slug}" salva.${zip ? ' Arquivos do site enviados.' : ''}`);
    } catch (e) { onError(apiError(e, 'Não foi possível salvar a página.')); }
    finally { setBusy(false); }
  };
  return <Dialog open onClose={onClose} maxWidth="md" fullWidth>
    <DialogTitle>{value.id ? 'Editar página' : 'Nova página de grupo'}</DialogTitle>
    <DialogContent><Grid container spacing={2} mt={0}>
      <Grid item xs={12}><Button variant="outlined" component="label">{zip ? `Trocar arquivo (${zip.name})` : value.id ? 'Enviar nova versão do site (.zip)' : 'Escolher o site (.zip)'}
        <input hidden type="file" accept=".zip,application/zip" onChange={e => setZip(e.target.files?.[0] ?? null)}/></Button>
        <Typography variant="caption" color="text.secondary" display="block" mt={.5}>A pasta do site compactada, com o index.html e as imagens e o vídeo
          (até 40 MB). Os links de entrar no grupo da página passam a contar os cliques sozinhos.</Typography></Grid>
      <Grid item xs={12} md={4}><TextField fullWidth required label="Endereço" value={value.slug} onChange={e => set({slug: e.target.value})}
        helperText={`/grupo/${value.slug || 'casa'}/`}/></Grid>
      <Grid item xs={12} md={8}><TextField fullWidth label="Nome da página" value={value.title} onChange={e => set({title: e.target.value})}
        helperText="Vazio: usa o título do index.html"/></Grid>
      <Grid item xs={12} md={6}><GroupPicker value={value.group_name} onChange={v => set({group_name: v})} label="Grupo do WhatsApp da página"
        helperText="Vai como nome do conteúdo nos eventos da Meta."/></Grid>
      <Grid item xs={12} md={6}><TextField fullWidth label="Convite do grupo" placeholder="https://chat.whatsapp.com/..." value={value.invite_url}
        onChange={e => set({invite_url: e.target.value})} helperText="Vazio: usa o link chat.whatsapp.com que está na página"/></Grid>
      <Grid item xs={12}><Typography fontWeight={700} mt={1}>Meta (Pixel e API de Conversões)</Typography></Grid>
      <Grid item xs={12} md={4}><TextField fullWidth label="ID do Pixel (conjunto de dados)" value={value.pixel_id} inputProps={{inputMode: 'numeric'}}
        onChange={e => set({pixel_id: e.target.value.replace(/\D/g, '')})}
        helperText="Se o Pixel tem lista de permissão de domínios, inclua o domínio desta página"/></Grid>
      <Grid item xs={12} md={8}><TextField fullWidth type="password" autoComplete="off" label="Token da API de Conversões" value={value.capi_token}
        onChange={e => set({capi_token: e.target.value})}
        helperText={value.has_capi_token ? 'Já salvo. Deixe vazio para manter; digite "-" para apagar.' : 'Gerenciador de Eventos > seu Pixel > Configurações > Gerar token de acesso'}/></Grid>
      <Grid item xs={12} md={4}><TextField select fullWidth label="Evento do clique em entrar" value={value.lead_event}
        onChange={e => set({lead_event: e.target.value})}>{EVENTS.map(([k, label]) => <MenuItem key={k} value={k}>{label}</MenuItem>)}</TextField></Grid>
      <Grid item xs={12} md={4}><TextField fullWidth label="Código de teste (opcional)" placeholder="TEST12345" value={value.test_event_code}
        onChange={e => set({test_event_code: e.target.value})} helperText="Só enquanto testa: apague depois"/></Grid>
      <Grid item xs={12} md={4}><FormControlLabel control={<Switch checked={value.active} onChange={e => set({active: e.target.checked})}/>} label="Página no ar"/></Grid>
      {value.test_event_code && <Grid item xs={12}><Alert severity="warning">Com o código de teste, os eventos aparecem em "Testar eventos" e
        <b> não entram nos relatórios nem na otimização dos anúncios</b>. Apague o código quando terminar de testar.</Alert></Grid>}
    </Grid></DialogContent>
    <DialogActions><Button onClick={onClose}>Cancelar</Button>
      <Button variant="contained" disabled={busy || value.slug.trim().length < 3 || (!value.id && !zip)} onClick={save}>{busy ? 'Salvando…' : 'Salvar'}</Button></DialogActions>
  </Dialog>;
}

function StatsDialog({page, onClose}: {page: Page | null; onClose: () => void}) {
  const [stats, setStats] = useState<Stats | null>(null), [days, setDays] = useState(30), [error, setError] = useState('');
  useEffect(() => {
    if (!page) return;
    setStats(null);
    api.get<Stats>(`/landing-pages/${page.id}/stats`, {params: {days}}).then(r => setStats(r.data)).catch(e => setError(apiError(e, 'Não foi possível carregar.')));
  }, [page, days]);
  if (!page) return null;
  const t = stats?.totals;
  return <Dialog open onClose={onClose} maxWidth="md" fullWidth>
    <DialogTitle>{page.title || page.slug}: visitas e cliques</DialogTitle>
    <DialogContent>
      <TextField select size="small" label="Período" value={days} onChange={e => setDays(Number(e.target.value))} sx={{mb: 2, minWidth: 160}}>
        {[7, 30, 90].map(d => <MenuItem key={d} value={d}>Últimos {d} dias</MenuItem>)}</TextField>
      {error && <Alert severity="error">{error}</Alert>}
      <Loading show={!stats && !error}/>
      {t && <>
        <Stack direction="row" gap={1} flexWrap="wrap" mb={2}>
          <Chip label={`${t.view} visitas`}/><Chip color="success" label={`${t.click} cliques em entrar`}/><Chip label={`Conversão ${rate(t)}`}/>
          {t.meta_ad_click > 0 && <Chip color="info" label={`${t.meta_ad_click} cliques vindos de anúncio`}/>}
          {page.has_capi_token && <Chip variant="outlined" label={`${t.meta_sent} enviados à Meta`}/>}
          {t.meta_error > 0 && <Chip color="error" label={`${t.meta_error} com erro na Meta`}/>}
        </Stack>
        {stats!.meta_errors.map((m, i) => <Alert key={i} severity="error" sx={{mb: 1}}>{m}</Alert>)}
        {page.pixel_id && !page.has_capi_token && t.meta_ad_click > 0 && <Alert severity="warning" sx={{mb: 2}}>
          Sem o token da API de Conversões, a Meta só fica sabendo destes cliques pelo Pixel do navegador, que bloqueadores e
          o navegador do Instagram costumam barrar. Se o Gerenciador de Anúncios mostra menos resultados que esta tela, confira
          em Gerenciador de Eventos &gt; seu Pixel &gt; Configurações &gt; <b>Permissões de tráfego</b> se o domínio desta página
          está na lista de permissão, e salve o token da API de Conversões em Editar.</Alert>}
        <Typography fontWeight={700} mb={.5}>Por origem</Typography>
        {stats!.by_source.length ? <Table size="small" sx={{mb: 2}}><TableHead><TableRow><TableCell>Origem (utm_source)</TableCell><TableCell>Campanha</TableCell>
          <TableCell align="right">Visitas</TableCell><TableCell align="right">Cliques</TableCell><TableCell align="right">Conversão</TableCell></TableRow></TableHead>
          <TableBody>{stats!.by_source.map(s => <TableRow key={s.source + s.campaign}><TableCell>{s.source}</TableCell><TableCell>{s.campaign || '–'}</TableCell>
            <TableCell align="right">{s.view}</TableCell><TableCell align="right">{s.click}</TableCell>
            <TableCell align="right">{s.view ? `${Math.round(s.click / s.view * 100)}%` : '–'}</TableCell></TableRow>)}</TableBody></Table>
          : <Typography variant="body2" color="text.secondary" mb={2}>Nenhuma visita no período.</Typography>}
        {stats!.by_day.length > 0 && <><Typography fontWeight={700} mb={.5}>Por dia</Typography>
          <Table size="small"><TableHead><TableRow><TableCell>Dia</TableCell><TableCell align="right">Visitas</TableCell><TableCell align="right">Cliques</TableCell></TableRow></TableHead>
            <TableBody>{[...stats!.by_day].reverse().map(d => <TableRow key={d.day}><TableCell>{new Date(d.day + 'T12:00').toLocaleDateString('pt-BR')}</TableCell>
              <TableCell align="right">{d.view}</TableCell><TableCell align="right">{d.click}</TableCell></TableRow>)}</TableBody></Table></>}
      </>}
    </DialogContent>
    <DialogActions><Button onClick={onClose}>Fechar</Button></DialogActions>
  </Dialog>;
}

/** Páginas de grupo (landing pages) servidas pelo Autopost em /grupo/<endereço>/, com Pixel e API de Conversões da Meta. */
export default function LandingPages() {
  const [pages, setPages] = useState<Page[] | null>(null), [error, setError] = useState(''), [notice, setNotice] = useState('');
  const [draft, setDraft] = useState<Draft | null>(null), [statsOf, setStatsOf] = useState<Page | null>(null);
  const sel = useSelection(); const confirm = useConfirm();
  const alive = useRef(true);
  const load = useCallback(() => api.get<Page[]>('/landing-pages').then(r => { if (alive.current) { setPages(r.data); setError(''); } })
    .catch(e => setError(apiError(e, 'Não foi possível carregar as páginas.'))), []);
  useEffect(() => { alive.current = true; load(); return () => { alive.current = false; }; }, [load]);
  const list = pages ?? [];
  const chosen = list.filter(p => sel.has(p.id));
  const body = (p: Page, patch: Partial<Draft> = {}): Draft => ({id: p.id, slug: p.slug, title: p.title, group_name: p.group_name, invite_url: p.invite_url,
    pixel_id: p.pixel_id, capi_token: '', test_event_code: p.test_event_code, lead_event: p.lead_event, active: p.active, has_capi_token: p.has_capi_token, ...patch});
  const testMeta = async (p: Page) => {
    setError(''); setNotice('');
    try {
      const {data} = await api.post<{test_event_code: string}>(`/landing-pages/${p.id}/test-meta`);
      setNotice(data.test_event_code ? `Evento de teste enviado. Confira em Gerenciador de Eventos > Testar eventos (código ${data.test_event_code}).`
        : 'A Meta aceitou o evento. Sem código de teste, ele conta como um evento de verdade: use um código de teste para conferir sem sujar os números.');
    } catch (e) { setError(apiError(e, 'A Meta recusou o evento.')); }
  };
  const bulk = async (kind: 'on' | 'off' | 'delete') => {
    if (kind === 'delete' && !await confirm.ask(`Excluir ${chosen.length} página(s)?`,
      'O endereço sai do ar e os arquivos e os números de visitas e cliques são apagados.', 'Excluir páginas')) return;
    const r = await eachItem(chosen, p => kind === 'delete' ? api.delete(`/landing-pages/${p.id}`) : api.put(`/landing-pages/${p.id}`, {...body(p, {active: kind === 'on'}), id: undefined, has_capi_token: undefined}));
    setNotice(`${r.ok} página(s) ${kind === 'delete' ? 'excluída(s)' : kind === 'on' ? 'no ar' : 'fora do ar'}.${r.failed ? ` ${r.failed} falharam.` : ''}`);
    sel.clear(); load();
  };

  return <Box>
    <Stack direction={{xs: 'column', sm: 'row'}} justifyContent="space-between" gap={1} mb={2}>
      <Typography color="text.secondary" variant="body2" maxWidth={720}>A página de cada grupo, no ar pelo Autopost. Cada visita e cada toque em
        "Entrar no grupo" são contados aqui e enviados à Meta (Pixel no navegador e API de Conversões pelo servidor), para medir e otimizar os anúncios.
        Nome e telefone de quem entra não são guardados.</Typography>
      <Button variant="contained" sx={{flexShrink: 0, alignSelf: 'flex-start'}} onClick={() => setDraft({...EMPTY})}>Nova página</Button>
    </Stack>
    <Feedback error={error} notice={notice} onRetry={load} onClose={() => { setError(''); setNotice(''); }}/>
    <Loading show={pages === null && !error}/>
    {pages?.length === 0 && <Empty text="Nenhuma página ainda. Envie o .zip do site do grupo em Nova página."/>}
    {list.length > 0 && <SelectAll total={list.length} selected={sel.count} onAll={() => sel.setAll(list.map(p => p.id))} onNone={sel.clear}/>}
    <Stack gap={1.5} mt={1}>
      {list.map(p => { const t = p.last_7d; const size = p.files.reduce((s, f) => s + f.size, 0);
        return <Card key={p.id} variant="outlined" sx={{opacity: p.active ? 1 : .65, borderColor: sel.has(p.id) ? 'primary.main' : undefined}}><CardContent>
          <Stack direction={{xs: 'column', md: 'row'}} gap={2}>
            <Checkbox checked={sel.has(p.id)} onChange={() => sel.toggle(p.id)} sx={{m: -1, alignSelf: 'flex-start'}} inputProps={{'aria-label': `Selecionar ${p.title}`}}/>
            <Box flex={1} minWidth={0}>
              <Stack direction="row" gap={1} alignItems="center" flexWrap="wrap">
                <Typography variant="h6" fontWeight={700}>{p.title || p.slug}</Typography>
                {!p.active && <Chip size="small" label="Fora do ar"/>}
                {p.pixel_id ? <Chip size="small" color="info" label={p.has_capi_token ? 'Pixel + API de Conversões' : 'Só Pixel'}/>
                  : <Chip size="small" color="warning" label="Sem Pixel"/>}
                {p.test_event_code && <Chip size="small" color="warning" label="Modo de teste"/>}
              </Stack>
              <MuiLink href={p.url} target="_blank" rel="noopener" sx={{wordBreak: 'break-all'}}>{p.url}</MuiLink>
              <Meta items={[p.group_name && `Grupo ${p.group_name}`, `Evento ${p.lead_event}`, `${p.files.length} arquivo(s), ${mb(size)}`,
                !p.invite_url && 'Sem convite do grupo: o botão não abre nada']}/>
              <Stack direction="row" gap={1} mt={1} flexWrap="wrap">
                <Chip size="small" label={`7 dias: ${t.view} visitas`}/><Chip size="small" color="success" label={`${t.click} cliques`}/>
                <Chip size="small" variant="outlined" label={`Conversão ${rate(t)}`}/>
                {t.meta_error > 0 && <Chip size="small" color="error" label={`${t.meta_error} erro(s) na Meta`}/>}
              </Stack>
            </Box>
            <Stack direction="row" gap={1} alignItems="flex-start" flexWrap="wrap">
              <Button size="small" variant="outlined" onClick={() => setStatsOf(p)}>Números</Button>
              <Button size="small" onClick={() => navigator.clipboard?.writeText(p.url).then(() => setNotice('Link copiado.'))}>Copiar link</Button>
              <Button size="small" disabled={!p.pixel_id || !p.has_capi_token} onClick={() => testMeta(p)}>Testar Meta</Button>
              <Button size="small" onClick={() => setDraft(body(p))}>Editar</Button>
            </Stack>
          </Stack>
        </CardContent></Card>; })}
    </Stack>
    <Typography variant="caption" color="text.secondary" display="block" mt={2}>Para saber de onde veio cada clique, use links com UTM nos anúncios e na bio,
      por exemplo <code>…/grupo/casa/?utm_source=instagram&amp;utm_campaign=reels-dez</code>. Os anúncios da Meta já mandam o fbclid sozinhos.</Typography>
    <PageDialog draft={draft} onClose={() => setDraft(null)} onSaved={t => { setDraft(null); setNotice(t); load(); }} onError={setError}/>
    <StatsDialog page={statsOf} onClose={() => setStatsOf(null)}/>
    <BulkBar count={sel.count} noun="página(s) selecionada(s)" onClear={sel.clear}>
      <Button size="small" variant="outlined" onClick={() => bulk('on')}>Pôr no ar</Button>
      <Button size="small" variant="outlined" onClick={() => bulk('off')}>Tirar do ar</Button>
      <Button size="small" variant="outlined" startIcon={<DeleteIcon/>} onClick={() => bulk('delete')}>Excluir</Button>
    </BulkBar>
    {confirm.dialog}
  </Box>;
}
