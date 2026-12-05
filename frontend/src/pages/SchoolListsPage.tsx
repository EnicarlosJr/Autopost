// Listas escolares: a lista de material de cada série, com até 3 produtos escolhidos por item.
// A extensão reconfere os preços (no seu Chrome) e a tela gera a página de orçamento para os pais.
import {useCallback, useEffect, useState} from 'react';
import {Link, useNavigate, useParams} from 'react-router-dom';
import {Alert, Box, Button, Card, Checkbox, Chip, Dialog, DialogActions, DialogContent, DialogTitle, IconButton, LinearProgress, Stack, Switch,
  Tab, Tabs, TextField, Tooltip, Typography} from '@mui/material';
import {api, apiError} from '../services/api';
import {captureInBrowser, captureWithAffiliateLink, runSchoolSearch} from '../services/sender';
import type {Autopilot, SchoolItem, SchoolList, SchoolListSummary, SchoolOption, SchoolSearch, SchoolSection, SchoolSuggestion, SharedProduct} from '../types/school';
import {Empty, Feedback, Loading} from '../components/Feedback';
import {Meta, PageHeader, PaymentNote, PriceTag} from '../components/Ui';
import {BulkBar, SelectAll, useConfirm, useSelection} from '../components/Bulk';
import {DeleteIcon} from '../components/Icons';
import {tokens} from '../theme';

const brl = (n: number) => n.toLocaleString('pt-BR', {style: 'currency', currency: 'BRL'});
const SECTION_LABEL: Record<SchoolSection, string> = {coletivo: 'Coletivo (vai para a escola)', individual: 'Individual (fica com a criança)'};

function ago(iso: string | null): string {
  if (!iso) return 'preço ainda não lido';
  const minutes = Math.round((Date.now() - new Date(iso).getTime()) / 60000);
  if (minutes < 60) return `conferido há ${Math.max(1, minutes)} min`;
  const hours = Math.round(minutes / 60);
  return hours < 48 ? `conferido há ${hours} h` : `conferido há ${Math.round(hours / 24)} dias`;
}

function range(t?: {min: number; max: number; items: number; priced: number}) {
  if (!t || !t.items) return 'sem itens';
  const money = t.min === t.max ? brl(t.min) : `${brl(t.min)} a ${brl(t.max)}`;
  return `${money} · ${t.priced} de ${t.items} itens com preço`;
}

/** Lê o produto no Chrome (nome, foto e preço) e grava no Autopost. */
async function readProduct(option: {product_id: number; original_url: string; affiliate_url: string}) {
  const data = await captureInBrowser(option.original_url, option.affiliate_url);
  await api.post(`/products/${option.product_id}/browser-data`, data);
}

const needsLink = (o: SchoolOption) => !o.has_affiliate_link || o.affiliate_ok === false;
const noPrice = (o: SchoolOption) => !o.unavailable && (o.price == null || o.price <= 0);
const plainText = (t: string) => t.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
// Palavras que não dizem qual é o produto ("papel" vale para ofício, crepom e higiênico).
const STOP = new Set(['de', 'da', 'do', 'das', 'dos', 'com', 'para', 'e', 'a', 'o', 'em', 'no', 'na', 'kit', 'cor', 'cores', 'tamanho',
  'papel', 'folha', 'folhas', 'pacote', 'pacotes', 'caixa', 'caixas', 'unidade', 'unidades', 'un', 'escolar', 'infantil', 'grande', 'pequeno', 'pequena']);
/** Palavras que definem o item ("cola", "branca", "90g"), para achar produtos parecidos. */
const keyWords = (t: string) => plainText(t).split(/[^a-z0-9]+/).filter(w => w.length > 1 && !STOP.has(w));
/** Links colados no campo: um ou vários (um por linha ou separados por espaço). */
const linksIn = (t: string) => t.split(/\s+/).map(x => x.trim()).filter(x => /^https?:\/\//.test(x));

/** Lê o produto e, se faltar (ou não abrir), gera o link de afiliado. Se o link falhar, grava ao menos o preço. */
async function readWithLink(option: SchoolOption): Promise<string> {
  if (!needsLink(option)) { await readProduct(option); return ''; }
  try {
    const data = await captureWithAffiliateLink(option.original_url);
    await api.post(`/products/${option.product_id}/browser-data`, data);
    return '';
  } catch (e) {
    await readProduct(option).catch(() => {});
    return `Produto lido, mas o link de afiliado não foi gerado: ${apiError(e, 'erro na extensão')}`;
  }
}

/** Pede à extensão a busca de equivalentes que estiver na fila (sem esperar: a tela recarrega sozinha). */
function kickSchoolSearch(onDone: () => void) {
  runSchoolSearch().catch(() => null).finally(onDone);
}

// ------------------------------------------------------------------ lista das listas

function NewListDialog({open, onClose, onCreated}: {open: boolean; onClose: () => void; onCreated: (id: number) => void}) {
  const [school, setSchool] = useState(''), [grade, setGrade] = useState(''), [year, setYear] = useState(new Date().getFullYear() + 1);
  const [error, setError] = useState(''), [busy, setBusy] = useState(false);
  const create = async () => {
    setBusy(true); setError('');
    try { const r = await api.post<SchoolList>('/school-lists', {school, grade, year}); onCreated(r.data.id); }
    catch (e) { setError(apiError(e, 'Não foi possível criar a lista.')); }
    finally { setBusy(false); }
  };
  return <Dialog open={open} onClose={onClose} maxWidth="xs" fullWidth>
    <DialogTitle>Nova lista escolar</DialogTitle>
    <DialogContent>
      {error && <Alert severity="error" sx={{mb: 2}}>{error}</Alert>}
      <Stack gap={2} pt={1}>
        <TextField label="Escola" value={school} onChange={e => setSchool(e.target.value)} placeholder="Ex.: Colégio CPCM"/>
        <TextField label="Série" required value={grade} onChange={e => setGrade(e.target.value)} placeholder="Ex.: Maternal II"/>
        <TextField label="Ano" type="number" value={year} onChange={e => setYear(Number(e.target.value) || year)} inputProps={{min: 2020, max: 2100}}/>
      </Stack>
    </DialogContent>
    <DialogActions><Button onClick={onClose}>Cancelar</Button>
      <Button variant="contained" disabled={busy || !grade.trim()} onClick={create}>Criar lista</Button></DialogActions>
  </Dialog>;
}

/** Convite da página dos pais para quem não tem conta no Mercado Pago: seu WhatsApp e a mensagem pronta. */
function MpHelpCard() {
  const [whatsapp, setWhatsapp] = useState(''), [message, setMessage] = useState(''), [fallback, setFallback] = useState('');
  const [preview, setPreview] = useState(''), [busy, setBusy] = useState(false), [note, setNote] = useState(''), [error, setError] = useState('');
  type Help = {whatsapp: string; message: string; default_message: string; preview_url: string};
  const apply = (d: Help) => { setWhatsapp(d.whatsapp); setMessage(d.message); setFallback(d.default_message); setPreview(d.preview_url); };
  useEffect(() => { api.get<Help>('/school-lists/settings/mp-help').then(r => apply(r.data)).catch(() => {}); }, []);
  const save = async () => {
    setBusy(true); setError(''); setNote('');
    try { apply((await api.put<Help>('/school-lists/settings/mp-help', {whatsapp, message})).data); setNote('Salvo.'); }
    catch (e) { setError(apiError(e, 'Não foi possível salvar.')); }
    finally { setBusy(false); }
  };
  return <Card sx={{p: 2.5, mb: 2}}>
    <Typography fontWeight={700}>Ajuda com o Mercado Pago (página dos pais)</Typography>
    <Typography fontSize={13.5} color="text.secondary" mb={1.5}>Quem responder que não tem conta no Mercado Pago vê o convite "Quero ajuda pelo WhatsApp",
      que abre o WhatsApp da pessoa com a mensagem pronta para o seu número. Sem número, o convite não aparece.</Typography>
    {error && <Alert severity="error" sx={{mb: 1.5}}>{error}</Alert>}
    <Stack direction={{xs: 'column', md: 'row'}} gap={1.5} alignItems={{md: 'flex-start'}}>
      <TextField size="small" label="Seu WhatsApp (com DDD)" placeholder="(11) 99999-0000" value={whatsapp} onChange={e => setWhatsapp(e.target.value)} sx={{minWidth: 220}}/>
      <TextField size="small" label="Mensagem que a pessoa vai enviar" multiline minRows={2} value={message} placeholder={fallback}
        onChange={e => setMessage(e.target.value)} sx={{flex: 1}} inputProps={{maxLength: 600}}
        helperText="Use {escola} e {serie} para o nome da escola e da série. Vazio = a mensagem padrão."/>
      <Stack direction="row" gap={1}>
        <Button variant="contained" disabled={busy} onClick={save}>Salvar</Button>
        {preview && <Button component="a" href={preview} target="_blank" rel="noopener">Testar link</Button>}
      </Stack>
    </Stack>
    {note && <Typography fontSize={13} color="success.main" mt={1}>{note}</Typography>}
  </Card>;
}

function RefreshTimesCard() {
  const [times, setTimes] = useState(''), [busy, setBusy] = useState(false), [note, setNote] = useState(''), [error, setError] = useState('');
  useEffect(() => { api.get<{times: string}>('/school-lists/settings/refresh').then(r => setTimes(r.data.times)).catch(() => {}); }, []);
  const save = async () => {
    setBusy(true); setError(''); setNote('');
    try { setTimes((await api.put<{times: string}>('/school-lists/settings/refresh', {times})).data.times); setNote('Salvo.'); }
    catch (e) { setError(apiError(e, 'Não foi possível salvar.')); }
    finally { setBusy(false); }
  };
  return <Card sx={{p: 2.5, mb: 2}}>
    <Typography fontWeight={700}>Conferência automática dos preços</Typography>
    <Typography fontSize={13.5} color="text.secondary" mb={1.5}>Em cada horário (de Brasília) começa uma rodada: a extensão relê no seu Chrome preço, Pix,
      Mercado Pago, cupom e estoque de todos os produtos das listas, um a cada 30 segundos (cerca de 4 horas para 500 produtos).
      O Chrome com a extensão precisa estar aberto. Vazio = a cada N horas, como definido em cada lista.</Typography>
    {error && <Alert severity="error" sx={{mb: 1.5}}>{error}</Alert>}
    <Stack direction={{xs: 'column', md: 'row'}} gap={1.5} alignItems={{md: 'flex-start'}}>
      <TextField size="small" label="Horários" placeholder="6, 11, 16" value={times} onChange={e => setTimes(e.target.value)} sx={{minWidth: 240}}
        helperText="Ex.: 6, 11, 16 ou 6h30, 12h, 18h"/>
      <Button variant="contained" disabled={busy} onClick={save}>Salvar</Button>
    </Stack>
    {note && <Typography fontSize={13} color="success.main" mt={1}>{note}</Typography>}
  </Card>;
}

function AutopilotCard() {
  const [data, setData] = useState<Autopilot | null>(null), [busy, setBusy] = useState(''), [note, setNote] = useState(''), [error, setError] = useState('');
  const [progress, setProgress] = useState<{done: number; total: number} | null>(null);
  const {ask, dialog} = useConfirm();
  const load = useCallback(() => api.get<Autopilot>('/school-lists/autopilot').then(r => setData(r.data)).catch(e => setError(apiError(e, 'Não foi possível carregar o piloto automático.'))), []);
  useEffect(() => { load(); const t = window.setInterval(load, 60000); return () => window.clearInterval(t); }, [load]);
  const run = async (label: string, job: () => Promise<string | void>) => {
    setBusy(label); setError(''); setNote('');
    try { const msg = await job(); if (msg) setNote(msg); await load(); }
    catch (e) { setError(apiError(e, 'Não foi possível concluir.')); }
    finally { setBusy(''); setProgress(null); }
  };
  if (!data) return error ? <Alert severity="error" sx={{mb: 2}}>{error}</Alert> : null;
  const pct = data.requests ? Math.round(data.searched_today / data.requests * 100) : 0;
  const makeLinks = () => run('links', async () => {
    let ok = 0, failed = 0;
    for (const [i, p] of data.missing_links.entries()) {
      setProgress({done: i, total: data.missing_links.length});
      try { const d = await captureWithAffiliateLink(p.original_url); await api.post(`/products/${p.product_id}/browser-data`, d); ok++; }
      catch { failed++; }
    }
    return `${ok} link(s) gerado(s)${failed ? `, ${failed} falharam (tente de novo)` : ''}.`;
  });
  return <Card sx={{p: 2.5, mb: 2}}>
    {dialog}
    <Stack direction={{xs: 'column', sm: 'row'}} justifyContent="space-between" gap={1}>
      <Box>
        <Typography fontWeight={700}>Piloto automático</Typography>
        <Typography fontSize={13.5} color="text.secondary">Uma vez por dia, a partir do primeiro horário de conferência, a extensão busca cada item diferente
          ({data.requests} pedidos para {data.items} itens: itens iguais em várias séries são buscados uma vez). As 3 opções de menor custo para cumprir o
          pedido entram sozinhas e o preço vem da própria busca. No coletivo, só entra o que é exatamente o pedido (nome, medida, cor e variação
          escritos no anúncio). Para não ocupar este computador, deixe "Listas escolares" marcado só no outro, nas Opções da extensão. Uma opção só é trocada por outra ao menos 3% mais barata. O que você escolher fica fixado.</Typography>
      </Box>
      <Stack direction="row" alignItems="center" gap={.5} flexShrink={0}>
        <Switch checked={data.enabled} disabled={Boolean(busy)} inputProps={{'aria-label': 'Piloto automático ligado'}}
          onChange={e => run('switch', async () => { setData((await api.put<Autopilot>('/school-lists/autopilot', {enabled: e.target.checked})).data); })}/>
        <Typography fontSize={14} fontWeight={600}>{data.enabled ? 'Ligado' : 'Desligado'}</Typography>
      </Stack>
    </Stack>
    {error && <Alert severity="error" sx={{mt: 1.5}}>{error}</Alert>}
    {data.enabled && <Box mt={1.5}>
      <Stack direction="row" justifyContent="space-between"><Typography fontSize={13.5}>Busca de hoje: <b>{data.searched_today} de {data.requests}</b>
        {data.queued > 0 && ` · ${data.queued} na fila`}{data.failed_today > 0 && ` · ${data.failed_today} falharam`}</Typography>
        <Typography fontSize={13} color="text.secondary">{data.auto_options} automáticas · {data.pinned_options} fixadas</Typography></Stack>
      <LinearProgress variant="determinate" value={pct} sx={{mt: .75, height: 6, borderRadius: 3}}/>
      {data.stalled && <Alert severity="warning" sx={{mt: 1.5}}>Há {data.queued} busca(s) na fila, mas a extensão não pega nenhuma
        {data.last_pickup_at ? ` desde ${new Date(data.last_pickup_at).toLocaleString('pt-BR', {day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit'})}` : ' ainda'}.
        Confira se algum Chrome com a extensão do Autopost (versão nova) está aberto, logado neste painel e com "Listas escolares"
        marcado nas Opções da extensão. Depois clique em "Buscar tudo agora".</Alert>}
    </Box>}
    <Stack direction="row" gap={1} flexWrap="wrap" mt={1.5}>
      <Button size="small" variant="outlined" disabled={!data.enabled || Boolean(busy)}
        onClick={() => run('run', async () => { const queued = (await api.post<{queued: number}>('/school-lists/autopilot/run')).data.queued; kickSchoolSearch(() => {}); return `${queued} busca(s) na fila. A extensão faz uma a cada 1 a 2 minutos.`; })}>
        Buscar tudo agora</Button>
      {data.pinned_options > 0 && <Button size="small" disabled={!data.enabled || Boolean(busy)}
        onClick={async () => { if (await ask('Deixar tudo no automático?', `As ${data.pinned_options} opções escolhidas por você nas opções 1 a 3 passam para o automático: a próxima busca pode trocá-las por mais baratas.`, 'Deixar no automático'))
          run('release', async () => `${(await api.post<{released: number}>('/school-lists/autopilot/release', {})).data.released} opção(ões) no automático.`); }}>
        Deixar tudo no automático</Button>}
      {data.missing_links.length > 0 && <Button size="small" variant="contained" disabled={Boolean(busy)} onClick={makeLinks}>
        {busy === 'links' && progress ? `Gerando ${progress.done + 1} de ${progress.total}…` : `Gerar links que faltam (${data.missing_links.length})`}</Button>}
    </Stack>
    {note && <Typography fontSize={13} color="success.main" mt={1}>{note}</Typography>}
    {data.recent.length > 0 && <Box mt={1.5}>
      <Typography fontWeight={700} fontSize={14} mb={.5}>Últimas buscas</Typography>
      <Stack gap={.25}>{data.recent.map(s => <Typography key={s.id} fontSize={12.5} color="text.secondary">
        {new Date(s.finished_at).toLocaleTimeString('pt-BR', {hour: '2-digit', minute: '2-digit'})} · <b>{s.name}</b>
        {s.term && ` (buscou "${s.term}")`}: {s.status === 'failed' ? `falhou${s.error ? `: ${s.error}` : ''}`
          : `${s.read} anúncio(s) lido(s), ${s.accepted} igual(is) ao pedido, ${s.changed} opção(ões) mudada(s)`}
        {s.status !== 'failed' && !s.accepted && Object.keys(s.rejected).length > 0
          && ` · recusados: ${Object.entries(s.rejected).map(([k, v]) => `${v} ${k}`).join(', ')}`}
        {s.status !== 'failed' && s.read === 0 && ' · a página do Mercado Livre veio vazia (confira se o site pede verificação neste Chrome)'}
      </Typography>)}</Stack>
    </Box>}
    {data.missing_links.length > 0 && <Typography fontSize={12.5} color="text.secondary" mt={1}>Só a opção que a página dos pais já traz escolhida (a mais barata)
      de cada item precisa do link de afiliado. Sem link, a página usa o link comum do Mercado Livre (sem comissão).</Typography>}
    {(data.empty.length > 0 || data.pinned_unavailable.length > 0) && <Box mt={2}>
      <Typography fontWeight={700} fontSize={14.5} mb={.75}>Precisa de você</Typography>
      <Stack gap={.75}>
        {data.empty.map(e => <Box key={e.name + e.color} sx={{border: `1px solid ${tokens.line}`, borderRadius: 1.5, p: 1.25}}>
          <Typography fontSize={14}><b>{e.name}</b>{e.color && ` · ${e.color}`}{e.requested && ` · pedido: ${e.requested}`} — sem opção com preço</Typography>
          <Typography fontSize={12.5} color="text.secondary">
            {e.search === 'queued' || e.search === 'running' ? 'Busca na fila.' : e.search === 'failed' ? `A busca falhou: ${e.error || 'erro na extensão'}.`
              : e.search ? `A busca não achou nada que cumpra o pedido${Object.keys(e.rejected).length ? ` (${Object.entries(e.rejected).map(([k, v]) => `${v} ${k}`).join(', ')})` : ''}. Escolha um produto à mão.`
              : 'Ainda não buscado.'}</Typography>
          <Stack direction="row" gap={.75} flexWrap="wrap" mt={.5}>{e.where.map(w =>
            <Chip key={w.item_id} size="small" clickable component={Link} to={`/school-lists/${w.list_id}`} label={`${w.grade}${w.school ? ` · ${w.school}` : ''}`}/>)}</Stack>
        </Box>)}
        {data.pinned_unavailable.map(p => <Box key={`${p.item_id}-${p.slot}`} sx={{border: `1px solid ${tokens.line}`, borderRadius: 1.5, p: 1.25}}>
          <Typography fontSize={14}><b>{p.name}</b> ({p.grade}): a opção fixada "{p.title}" acabou no Mercado Livre.</Typography>
          <Button size="small" component={Link} to={`/school-lists/${p.list_id}`}>Abrir a lista</Button>
        </Box>)}
      </Stack>
    </Box>}
  </Card>;
}

export function SchoolListsPage() {
  const [lists, setLists] = useState<SchoolListSummary[]>([]), [loading, setLoading] = useState(true), [error, setError] = useState('');
  const [open, setOpen] = useState(false);
  const navigate = useNavigate();
  const load = useCallback(async () => {
    setLoading(true);
    try { setLists((await api.get<SchoolListSummary[]>('/school-lists')).data); setError(''); }
    catch (e) { setError(apiError(e, 'Não foi possível carregar as listas.')); }
    finally { setLoading(false); }
  }, []);
  useEffect(() => { load(); }, [load]);
  return <>
    <PageHeader title="Listas escolares" description="A lista de material de cada série, com os produtos que você escolheu para cada item. O Autopost reconfere os preços e gera a página de orçamento para os pais."
      actions={<><Button variant="outlined" component={Link} to="/school-lists/products">Produtos das listas</Button>
        <Button variant="outlined" component={Link} to="/school-lists/visitors">Responsáveis</Button>
        <Button variant="contained" onClick={() => setOpen(true)}>Nova lista</Button></>}/>
    <Feedback error={error} onRetry={load} onClose={() => setError('')}/>
    <Loading show={loading}/>
    <AutopilotCard/>
    <RefreshTimesCard/>
    <MpHelpCard/>
    {!loading && !lists.length && <Empty text="Nenhuma lista ainda. Crie a primeira com a série e cole os itens da lista da escola."/>}
    <Stack gap={1.5}>
      {lists.map(l => <Card key={l.id} component={Link} to={`/school-lists/${l.id}`} sx={{p: 2.5, textDecoration: 'none', color: 'inherit', '&:hover': {borderColor: tokens.ink}}}>
        <Stack direction={{xs: 'column', sm: 'row'}} justifyContent="space-between" gap={1}>
          <Box>
            <Typography fontWeight={700} fontSize={17}>{l.grade} · {l.year}</Typography>
            <Typography color="text.secondary" fontSize={14}>{l.school || 'Escola não informada'}</Typography>
          </Box>
          <Stack alignItems={{sm: 'flex-end'}} gap={.5}>
            <Typography fontSize={14}><b>Coletivo:</b> {range(l.totals.coletivo)}</Typography>
            <Typography fontSize={14}><b>Individual:</b> {range(l.totals.individual)}</Typography>
          </Stack>
        </Stack>
        <Box mt={1}><Meta items={[ago(l.oldest_capture).replace('conferido', 'preço mais antigo conferido'),
          l.public ? 'publicada' : 'não publicada', l.visitors > 0 && `${l.visitors} responsável(is)`, l.empty_items > 0 && `${l.empty_items} item(ns) sem produto`, l.missing_links > 0 && `${l.missing_links} opção(ões) sem link de afiliado`]}/></Box>
      </Card>)}
    </Stack>
    <NewListDialog open={open} onClose={() => setOpen(false)} onCreated={id => navigate(`/school-lists/${id}`)}/>
  </>;
}

// ------------------------------------------------------------------ editor

/** Ao trocar o produto, a quantidade digitada por você continua; a automática é recalculada pelo novo anúncio. */
const manualQty = (option?: SchoolOption) => option && !option.qty_auto ? {buy_qty: option.buy_qty} : {};

function QtyNote({option, onAuto}: {option: SchoolOption; onAuto: () => void}) {
  if (option.qty_auto) return option.qty_note
    ? <Typography fontSize={12} color="text.secondary">Quantidade: {option.qty_note}</Typography> : null;
  if (option.auto_qty == null || option.auto_qty === option.buy_qty) return null;
  return <Stack direction="row" alignItems="center" gap={.5} flexWrap="wrap">
    <Typography fontSize={12} color="warning.dark">Pelo pedido da escola seriam {option.auto_qty} ({option.qty_note}).</Typography>
    <Button size="small" sx={{minWidth: 0, px: .75, py: 0}} onClick={onAuto}>Usar {option.auto_qty}</Button>
  </Stack>;
}

function OptionCard({list, item, slot, option, onChange, onError, onNotice}: {list: SchoolList; item: SchoolItem; slot: number; option?: SchoolOption;
  onChange: (list: SchoolList) => void; onError: (m: string) => void; onNotice: (m: string) => void}) {
  const [url, setUrl] = useState(''), [busy, setBusy] = useState(''), [editing, setEditing] = useState(false), [picking, setPicking] = useState(false);
  const run = async (label: string, job: () => Promise<void>) => {
    setBusy(label);
    try { await job(); } catch (e) { onError(apiError(e, 'Não foi possível concluir.')); } finally { setBusy(''); }
  };
  const reload = async () => onChange((await api.get<SchoolList>(`/school-lists/${list.id}`)).data);
  /** Um link vai para esta vaga; vários colados de uma vez ocupam esta e as próximas vagas livres, em ordem. */
  const save = () => run('Lendo o produto…', async () => {
    const links = linksIn(url);
    const used = new Set(item.options.map(o => o.slot).filter(n => n !== slot));
    const free = Array.from({length: item.max_options || 3}, (_, n) => n).filter(n => n >= slot && !used.has(n));
    const plan = links.slice(0, free.length).map((link, n) => [free[n], link] as const);
    let spread = 0, last: SchoolList | null = null;
    for (const [n, [target, link]] of plan.entries()) {
      setBusy(plan.length > 1 ? `Lendo ${n + 1} de ${plan.length}…` : 'Lendo o produto…');
      const r = await api.put<SchoolList & {product_id: number; spread?: number}>(`/school-lists/items/${item.id}/options/${target}`,
        {url: link, label: target === slot ? option?.label || '' : '', ...(target === slot ? manualQty(option) : {}), watch: target === slot ? option?.watch ?? true : true});
      last = r.data; onChange(r.data); spread = Math.max(spread, r.data.spread || 0);
      const saved = r.data.items.find(i => i.id === item.id)?.options.find(o => o.slot === target);
      if (saved) {
        setBusy(plan.length > 1 ? `Link ${n + 1} de ${plan.length}…` : 'Lendo e gerando o link…');
        try { const warning = await readWithLink(saved); if (warning) onError(warning); }
        catch (e) { onError(`Produto salvo, mas a leitura pelo navegador falhou: ${apiError(e, 'erro na extensão')}`); }
      }
    }
    setUrl(''); setEditing(false);
    if (links.length > plan.length) onError(`${links.length - plan.length} link(s) ficaram de fora: este item aceita no máximo ${item.max_options} opções.`);
    if (plan.length > 1) onNotice(`${plan.length} opções salvas${spread ? ` (e nas ${spread} lista(s) com o mesmo item)` : ''}.`);
    else if (spread) onNotice(`Também escolhido em ${spread} lista(s) com o mesmo item.`);
    if (last) {
      await reload();
      // Com o produto lido, a extensão procura o mesmo produto para as outras opções e um mais barato.
      kickSchoolSearch(() => { reload().catch(() => {}); });
    }
  });
  const patch = (body: Partial<SchoolOption>) => run('Salvando…', async () => {
    onChange((await api.patch<SchoolList>(`/school-lists/items/${item.id}/options/${slot}`, body)).data);
  });
  const count = linksIn(url).length;
  // Item ainda vazio: uma faixa só (campo do link e botões lado a lado). Com opções, um cartão como os outros.
  const wide = !item.options.length && !editing;
  if (!option || editing) return <Box sx={{border: wide ? 0 : `1px dashed ${tokens.line}`, borderRadius: 2, p: wide ? 0 : 1.25,
    display: 'flex', flexDirection: wide ? {xs: 'column', md: 'row'} : 'column', gap: 1, alignItems: wide ? {md: 'center'} : 'stretch', gridColumn: wide ? '1 / -1' : undefined}}>
    <Tooltip placement="top-start" title="Prefira a página de catálogo (/p/MLB…): o ML mostra nela a melhor oferta do mesmo produto. Pode colar vários links de uma vez.">
      <TextField size="small" multiline maxRows={4} label={option ? `Trocar ${option.label}` : `Opção ${slot + 1}: cole o link (ou vários)`} value={url}
        onChange={e => setUrl(e.target.value)} placeholder="https://www.mercadolivre.com.br/…/p/MLB…" sx={{flex: 1}}
        onKeyDown={e => { if (e.key === 'Enter' && !e.shiftKey && count && !busy) { e.preventDefault(); save(); } }}
        inputProps={{'data-item-link': item.id}}
        helperText={count > 1 ? `${count} links: viram as opções ${slot + 1} em diante.` : undefined}/>
    </Tooltip>
    <Stack direction="row" gap={1} flexWrap="wrap" alignItems="center" flexShrink={0}>
      <Button size="small" variant="contained" disabled={!count || Boolean(busy)} onClick={save}>{busy || (count > 1 ? `Salvar ${count} links` : 'Salvar e ler')}</Button>
      <Button size="small" disabled={Boolean(busy)} onClick={() => setPicking(true)}>Usar de outra lista</Button>
      {wide && !item.search && <Button size="small" disabled={Boolean(busy)} onClick={() => run('Buscando…', async () => {
        onChange((await api.post<SchoolList>(`/school-lists/items/${item.id}/search`)).data); kickSchoolSearch(() => { reload().catch(() => {}); });
        onNotice('Busca de equivalentes na fila da extensão.'); })}>Buscar equivalentes</Button>}
      {editing && <Button size="small" onClick={() => setEditing(false)}>Cancelar</Button>}
    </Stack>
    <SharedProductPicker item={item} open={picking} onClose={() => setPicking(false)} onPick={p => run('Salvando…', async () => {
      setPicking(false);
      const r = await api.put<SchoolList & {spread?: number}>(`/school-lists/items/${item.id}/options/${slot}`,
        {product_id: p.product_id, label: option?.label || '', ...manualQty(option), watch: option?.watch ?? true});
      onChange(r.data); setEditing(false);
      onNotice(`Produto de outra lista usado aqui${r.data.spread ? ` e em mais ${r.data.spread} lista(s) com o mesmo item` : ''}. Uma leitura de preço vale para todas.`);
    })}/>
  </Box>;
  const stale = !option.captured_at;
  return <Box sx={{border: `1px solid ${tokens.line}`, borderRadius: 2, p: 1.5, display: 'grid', gap: 1, alignContent: 'start', bgcolor: '#fff'}}>
    <Stack direction="row" justifyContent="space-between" alignItems="center" gap={1}>
      <TextField size="small" variant="standard" value={option.label} inputProps={{'aria-label': 'Nome da opção', maxLength: 40}}
        onChange={e => onChange(replaceOption(list, item, slot, {label: e.target.value}))} onBlur={e => patch({label: e.target.value})} sx={{maxWidth: 140}}/>
      <Tooltip title={option.qty_auto ? 'Calculada pelo pedido da escola e pela embalagem do anúncio. Digite para fixar outra.' : 'Quantidade digitada por você.'}>
        <TextField size="small" type="number" label={option.qty_auto && option.auto_qty != null ? 'Qtd. (auto)' : 'Qtd.'} value={option.buy_qty} sx={{width: 88}} inputProps={{min: 1, max: 999}}
          onChange={e => onChange(replaceOption(list, item, slot, {buy_qty: Math.max(1, Number(e.target.value) || 1), qty_auto: false}))}
          onBlur={e => { const qty = Math.max(1, Number(e.target.value) || 1); if (!option.qty_auto || qty !== option.auto_qty) patch({buy_qty: qty}); }}/>
      </Tooltip>
    </Stack>
    <QtyNote option={option} onAuto={() => patch({qty_auto: true})}/>
    <Stack direction="row" gap={1.25}>
      {option.image_url
        ? <Box component="img" src={option.image_url} alt="" sx={{width: 72, height: 72, objectFit: 'contain', borderRadius: 1.5, border: `1px solid ${tokens.line}`, flexShrink: 0, bgcolor: '#fff'}}/>
        : <Box sx={{width: 72, height: 72, borderRadius: 1.5, bgcolor: tokens.paper, flexShrink: 0}}/>}
      <Box minWidth={0}>
        <Typography fontSize={13.5} fontWeight={600} sx={{display: '-webkit-box', WebkitLineClamp: 3, WebkitBoxOrient: 'vertical', overflow: 'hidden'}}>
          {option.title || 'Aguardando leitura do produto'}</Typography>
        <PriceTag price={option.price} original={option.original_price} note={option.price_note} size="sm"/>
      </Box>
    </Stack>
    <PaymentNote note={option.price_note} regular={option.regular_price} price={option.price}/>
    {/mercado pago/i.test(option.price_note) && <Typography fontSize={12} color="text.secondary">Na página dos pais, cada um diz se tem conta no Mercado Pago e vê o preço certo.</Typography>}
    {option.coupon && <Typography fontSize={12.5} fontWeight={700} color="success.dark">🎟️ {option.coupon} <Box component="span" fontWeight={400} color="text.secondary">(aparece na página dos pais e nas mensagens; não entra no total)</Box></Typography>}
    {option.price_conditions && <Typography fontSize={12} color="text.secondary">Condições vistas no ML: {option.coupon ? option.price_conditions.split(' · ').filter(c => c !== 'cupom disponível').join(' · ') || 'cupom' : option.price_conditions}</Typography>}
    <Meta items={[option.store, ago(option.captured_at), option.price != null && option.buy_qty > 1 && `${option.buy_qty} × = ${brl((option.regular_price && option.regular_price > option.price ? option.regular_price : option.price) * option.buy_qty)}`]}/>
    <Stack direction="row" gap={.75} flexWrap="wrap">
      {slot < 3 && (option.auto
        ? <Tooltip title="Escolhida pelo piloto automático: a busca do dia pode trocá-la por uma ao menos 3% mais barata. Fixe para manter.">
          <Chip size="small" color="info" label="Automática"/></Tooltip>
        : <Tooltip title="Escolhida por você: o piloto automático não troca esta opção.">
          <Chip size="small" variant="outlined" label="Fixada por você"/></Tooltip>)}
      {option.catalog_id ? <Chip size="small" color="success" variant="outlined" label={`Catálogo ${option.catalog_id}`}/>
        : <Tooltip title="Anúncio sem página de catálogo: o Autopost acompanha só este anúncio, não as outras ofertas do mesmo produto.">
          <Chip size="small" color="warning" variant="outlined" label="Anúncio avulso"/></Tooltip>}
      {option.has_affiliate_link && option.affiliate_ok === false
        ? <Tooltip title="Na última conferência o link meli.la não abriu o produto. A página dos pais usa o link comum (sem comissão) até você gerar de novo.">
          <Chip size="small" color="error" variant="outlined" label="Link não abre"/></Tooltip>
        : <Chip size="small" variant="outlined" color={option.has_affiliate_link ? 'success' : 'warning'}
          label={option.has_affiliate_link ? (option.affiliate_ok ? 'Link de afiliado conferido' : 'Com link de afiliado') : 'Sem link de afiliado'}/>}
      {!option.unavailable && option.captured_at && (option.price == null || option.price <= 0) && <Tooltip title="A leitura trouxe preço zerado. A opção fica fora da página dos pais e do total até uma leitura boa: use Ler agora.">
        <Chip size="small" color="error" label="Sem preço (R$ 0,00)"/></Tooltip>}
      {option.unavailable && <Tooltip title="O Mercado Livre disse que acabou ou pausou. O item continua na lista; esta opção sai da página dos pais até voltar, e o Autopost procura um substituto.">
        <Chip size="small" color="error" label="Indisponível no ML"/></Tooltip>}
    </Stack>
    {option.last_error && <Typography fontSize={12.5} color="error.main">Última conferência falhou: {option.last_error}</Typography>}
    <Stack direction="row" alignItems="center" gap={.5}>
      <Switch size="small" checked={option.watch} onChange={e => patch({watch: e.target.checked})} inputProps={{'aria-label': 'Conferir preço automaticamente'}}/>
      <Typography fontSize={13}>Conferir preço automaticamente</Typography>
    </Stack>
    <Stack direction="row" gap={.75} flexWrap="wrap">
      <Button size="small" variant={stale ? 'contained' : 'outlined'} disabled={Boolean(busy)}
        onClick={() => run('Lendo…', async () => { await readProduct(option); await reload(); onNotice('Preço atualizado.'); })}>{busy === 'Lendo…' ? busy : 'Ler agora'}</Button>
      {needsLink(option) && <Button size="small" variant="outlined" disabled={Boolean(busy)}
        onClick={() => run('Gerando link…', async () => {
          const data = await captureWithAffiliateLink(option.original_url);
          await api.post(`/products/${option.product_id}/browser-data`, data); await reload(); onNotice('Link de afiliado gravado.');
        })}>{busy === 'Gerando link…' ? busy : option.has_affiliate_link ? 'Gerar link de novo' : 'Gerar link de afiliado'}</Button>}
      <Button size="small" disabled={Boolean(busy)} onClick={() => setEditing(true)}>Trocar</Button>
      {slot < 3 && <Button size="small" disabled={Boolean(busy)} onClick={() => patch({auto: !option.auto})}>{option.auto ? 'Fixar' : 'Deixar no automático'}</Button>}
      <Tooltip title="Tira este anúncio daqui e das listas com o mesmo item, não deixa o automático escolhê-lo de novo e busca outro para a vaga.">
        <Button size="small" color="error" disabled={Boolean(busy)}
          onClick={() => run('Removendo…', async () => {
            onChange((await api.post<SchoolList>(`/school-lists/items/${item.id}/options/${slot}/veto`)).data);
            onNotice('Anúncio descartado. A busca de um substituto está na fila.');
            kickSchoolSearch(() => { reload().catch(() => {}); });
          })}>Não usar este</Button></Tooltip>
      <Button size="small" color="error" disabled={Boolean(busy)}
        onClick={() => run('Removendo…', async () => onChange((await api.delete<SchoolList>(`/school-lists/items/${item.id}/options/${slot}`)).data))}>Remover</Button>
    </Stack>
  </Box>;
}

const SLOT_NAME = (item: SchoolItem, slot: number) =>
  item.options.find(o => o.slot === slot)?.label || `Opção ${slot + 1}`;
/** Opções que aparecem no item: as preenchidas e mais uma vaga vazia (até o máximo da seção). */
function slotsOf(item: SchoolItem): number[] {
  const used = item.options.map(o => o.slot);
  const next = Array.from({length: item.max_options || 8}, (_, i) => i).find(i => !used.includes(i));
  return [...used, ...(next === undefined ? [] : [next])].sort((a, b) => a - b);
}
const freeSlot = (item: SchoolItem) => Array.from({length: item.max_options || 3}, (_, i) => i).find(i => !item.options.some(o => o.slot === i));

function SuggestionRow({s, action, busy, onUse, onDismiss}: {s: SchoolSuggestion; action: string; busy: boolean; onUse: () => void; onDismiss: () => void}) {
  return <Stack direction={{xs: 'column', sm: 'row'}} gap={1.25} alignItems={{sm: 'center'}} sx={{p: 1, borderRadius: 1.5, border: `1px solid ${tokens.line}`, bgcolor: '#fff'}}>
    <Stack direction="row" gap={1.25} flex={1} minWidth={0} alignItems="center">
      {s.image_url ? <Box component="img" src={s.image_url} alt="" referrerPolicy="no-referrer" sx={{width: 52, height: 52, objectFit: 'contain', borderRadius: 1, flexShrink: 0}}/>
        : <Box sx={{width: 52, height: 52, borderRadius: 1, bgcolor: tokens.paper, flexShrink: 0}}/>}
      <Box minWidth={0}>
        <Typography fontSize={13.5} fontWeight={600} sx={{display: '-webkit-box', WebkitLineClamp: 2, WebkitBoxOrient: 'vertical', overflow: 'hidden'}}>{s.title}</Typography>
        <Stack direction="row" gap={.5} flexWrap="wrap" mt={.25}>
          {s.signals.map(x => <Chip key={x} size="small" label={x} variant="outlined" sx={{height: 20, fontSize: 11.5}}/>)}
        </Stack>
      </Box>
    </Stack>
    <Stack direction="row" gap={1} alignItems="center" justifyContent="flex-end">
      <Box textAlign="right" maxWidth={240}><PriceTag price={s.price} original={s.original_price} note={s.price_note} size="sm"/>
        <PaymentNote note={s.price_note} regular={s.regular_price} price={s.price}/>
        {s.buy_qty != null && s.buy_qty > 1 && s.cost != null && <Tooltip title={s.qty_note || ''}>
          <Typography fontSize={12} fontWeight={700}>Comprar {s.buy_qty}: {brl(s.cost)}</Typography></Tooltip>}</Box>
      <Button size="small" variant="contained" disabled={busy} onClick={onUse}>{action}</Button>
      <Button size="small" component="a" href={s.link} target="_blank" rel="noopener">Ver</Button>
      <Button size="small" color="inherit" disabled={busy} onClick={onDismiss}>Descartar</Button>
    </Stack>
  </Stack>;
}

const SEARCH_STATUS: Record<SchoolSearch['status'], string> = {
  queued: 'Na fila: a extensão vai buscar no Mercado Livre pelo seu Chrome.', running: 'Buscando no Mercado Livre pelo seu Chrome…',
  done: '', no_results: 'Nenhum anúncio igual passou na conferência.', failed: 'A busca falhou.',
};

function Suggestions({list, item, onChange, onError, onNotice}: {list: SchoolList; item: SchoolItem; onChange: (l: SchoolList) => void; onError: (m: string) => void; onNotice: (m: string) => void}) {
  const [busy, setBusy] = useState(false);
  const search = item.search;
  const reload = async () => onChange((await api.get<SchoolList>(`/school-lists/${list.id}`)).data);
  const start = async () => {
    setBusy(true);
    try { onChange((await api.post<SchoolList>(`/school-lists/items/${item.id}/search`)).data); kickSchoolSearch(() => { reload().catch(() => {}); }); }
    catch (e) { onError(apiError(e, 'Não foi possível buscar.')); }
    finally { setBusy(false); }
  };
  const use = async (s: SchoolSuggestion, slot: number) => {
    setBusy(true);
    try {
      const r = await api.post<SchoolList>(`/school-lists/items/${item.id}/suggestions/use`, {listing_id: s.listing_id, slot});
      onChange(r.data);
      const option = r.data.items.find(i => i.id === item.id)?.options.find(o => o.slot === slot);
      const warning = option ? await readWithLink(option) : '';
      await reload();
      if (warning) onError(warning); else onNotice(`${SLOT_NAME(item, slot)} preenchida, com link de afiliado.`);
    } catch (e) { onError(apiError(e, 'Não foi possível usar a sugestão.')); }
    finally { setBusy(false); }
  };
  const dismiss = async (s: SchoolSuggestion) => {
    try { onChange((await api.post<SchoolList>(`/school-lists/items/${item.id}/suggestions/dismiss`, {external_id: s.external_id})).data); }
    catch (e) { onError(apiError(e, 'Não foi possível descartar.')); }
  };
  const groups = search ? Object.entries(search.slots).filter(([, rows]) => rows.length).sort(([a], [b]) => Number(a) - Number(b)) : [];
  const reasons = search ? Object.entries(search.reasons).map(([k, v]) => `${k} (${v})`).join(', ') : '';
  const waiting = search && (search.status === 'queued' || search.status === 'running');
  const found = groups.reduce((a, [, rows]) => a + rows.length, 0) + (search?.cheaper.length || 0);
  // Recolhido: uma linha só. Abre sozinho quando há sugestões; o motivo das recusas fica num "ver detalhes".
  return <Box mt={1.25} sx={{borderTop: `1px dashed ${tokens.line}`, pt: 1}}>
    <Stack direction="row" justifyContent="space-between" alignItems="center" gap={1} flexWrap="wrap">
      <Typography fontSize={13} color="text.secondary" sx={{minWidth: 0}}>
        <Box component="span" fontWeight={700} color="text.primary">Equivalentes{found ? ` (${found})` : ''}</Box>
        {search && ` · ${SEARCH_STATUS[search.status] || `${search.result_count} lidos, ${search.accepted} iguais ao item`}`}
        {search?.error ? ` · ${search.error}` : ''}
        {search && !waiting && reasons && <Tooltip title={`Recusados por: ${reasons}`}><Box component="span" sx={{textDecoration: 'underline dotted', cursor: 'help', ml: .5}}>por que recusados?</Box></Tooltip>}
      </Typography>
      <Button size="small" disabled={busy || Boolean(waiting)} onClick={start}>{waiting ? 'Buscando…' : search ? 'Buscar de novo' : 'Buscar equivalentes'}</Button>
    </Stack>
    {waiting && <LinearProgress sx={{mt: 1}}/>}
    {groups.map(([slot, rows]) => <Box key={slot} mt={1.25}>
      <Typography fontSize={13} fontWeight={600} mb={.75}>Para a opção {SLOT_NAME(item, Number(slot))} (vazia)</Typography>
      <Stack gap={.75}>{rows.map(s => <SuggestionRow key={s.listing_id} s={s} busy={busy} action={`Usar na ${SLOT_NAME(item, Number(slot))}`}
        onUse={() => use(s, Number(slot))} onDismiss={() => dismiss(s)}/>)}</Stack>
    </Box>)}
    {search && search.cheaper.length > 0 && <Box mt={1.25}>
      <Typography fontSize={13} fontWeight={600} mb={.75} color="success.main">Mais barato que as opções atuais</Typography>
      <Stack gap={.75}>{search.cheaper.map(s => { const extra = item.section === 'individual' ? freeSlot(item) : undefined;
        return <SuggestionRow key={s.listing_id} s={s} busy={busy} action={extra !== undefined ? `Adicionar como ${SLOT_NAME(item, extra)}` : `Trocar a ${SLOT_NAME(item, 0)}`}
          onUse={() => use(s, extra ?? 0)} onDismiss={() => dismiss(s)}/>; })}</Stack>
    </Box>}
  </Box>;
}

function replaceOption(list: SchoolList, item: SchoolItem, slot: number, change: Partial<SchoolOption>): SchoolList {
  return {...list, items: list.items.map(i => i.id !== item.id ? i : {...i, options: i.options.map(o => o.slot === slot ? {...o, ...change} : o)})};
}

function ItemCard({list, item, onChange, onError, onNotice}: {list: SchoolList; item: SchoolItem; onChange: (l: SchoolList) => void; onError: (m: string) => void; onNotice: (m: string) => void}) {
  const confirm = useConfirm();
  const [name, setName] = useState(item.name), [requested, setRequested] = useState(item.requested), [color, setColor] = useState(item.color);
  useEffect(() => { setName(item.name); setRequested(item.requested); setColor(item.color); }, [item.name, item.requested, item.color]);
  const save = async (body: Record<string, string | boolean>) => {
    try { onChange((await api.patch<SchoolList>(`/school-lists/items/${item.id}`, body)).data); }
    catch (e) { onError(apiError(e, 'Não foi possível salvar o item.')); }
  };
  const remove = async () => {
    if (!await confirm.ask('Excluir item?', `"${item.name}" e as opções escolhidas saem da lista. Os produtos continuam em Produtos.`, 'Excluir item')) return;
    try { onChange((await api.delete<SchoolList>(`/school-lists/items/${item.id}`)).data); } catch (e) { onError(apiError(e, 'Não foi possível excluir.')); }
  };
  const bySlot = new Map(item.options.map(o => [o.slot, o]));
  const twinsWithOptions = item.same.filter(t => t.options > 0 && t.linked);
  const copy = async () => {
    try { const r = await api.post<SchoolList & {copied: number}>(`/school-lists/items/${item.id}/copy-from-same`); onChange(r.data);
      onNotice(`${r.data.copied} opção(ões) trazida(s) do mesmo item em outra lista.`); }
    catch (e) { onError(apiError(e, 'Não foi possível copiar.')); }
  };
  return <Card sx={{p: {xs: 1.5, md: 1.75}, scrollMarginTop: 72}} id={`item-${item.id}`}>
    <Stack direction={{xs: 'column', md: 'row'}} gap={1.5} alignItems={{md: 'center'}} mb={1}>
      <TextField size="small" label="Item" value={name} onChange={e => setName(e.target.value)} onBlur={() => name.trim() && name !== item.name && save({name})} sx={{flex: 2}}/>
      <TextField size="small" label="Como a escola pede" value={requested} placeholder="Ex.: 2 unidades" onChange={e => setRequested(e.target.value)}
        onBlur={() => requested !== item.requested && save({requested})} sx={{flex: 1}}/>
      <TextField size="small" label="Cor" value={color} onChange={e => setColor(e.target.value)} onBlur={() => color !== item.color && save({color})} sx={{flex: 1}}/>
      <IconButton aria-label={`Excluir ${item.name}`} onClick={remove}><DeleteIcon/></IconButton>
    </Stack>
    {item.same.length > 0 && <Stack direction="row" alignItems="center" gap={1} flexWrap="wrap" mb={1}
      sx={{px: 1, py: .25, borderRadius: 1.5, bgcolor: item.linked ? '#EEF4FF' : tokens.paper}}>
      <Tooltip title={item.same.map(t => `${t.grade}${t.year !== list.year ? ` ${t.year}` : ''}${t.school && t.school !== list.school ? ` (${t.school})` : ''}`).join(', ')}>
        <Chip size="small" variant="outlined" label={`Igual em ${item.same.length} outra(s) lista(s)`}/></Tooltip>
      <Switch size="small" checked={item.linked} onChange={e => save({linked: e.target.checked})}
        inputProps={{'aria-label': 'Editar junto com os iguais'}}/>
      <Typography fontSize={13}>{item.linked ? 'Editar junto: o produto escolhido aqui vai para as outras listas.' : 'Só nesta lista.'}</Typography>
      {item.linked && !item.options.length && twinsWithOptions.length > 0 && <Button size="small" variant="contained" onClick={copy}>
        Usar as opções de {twinsWithOptions[0].grade} ({twinsWithOptions[0].options})</Button>}
    </Stack>}
    <Box sx={{display: 'grid', gridTemplateColumns: {xs: '1fr', md: 'repeat(3, minmax(0, 1fr))'}, gap: 1.5}}>
      {slotsOf(item).map(slot => <OptionCard key={slot} list={list} item={item} slot={slot} option={bySlot.get(slot)} onChange={onChange} onError={onError} onNotice={onNotice}/>)}
    </Box>
    {(item.options.length > 0 || item.search) && <Suggestions list={list} item={item} onChange={onChange} onError={onError} onNotice={onNotice}/>}
    {confirm.dialog}
  </Card>;
}


/** Dados gravados da lista (PUT exige todos os campos): mistura os atuais com o que mudou. */
function listBody(list: SchoolList, change: Partial<{school: string; grade: string; year: number; public: boolean; contact: string; turmas: string[]}> = {}) {
  return {school: list.school, grade: list.grade, year: list.year, notes: list.notes, refresh_hours: list.refresh_hours,
    public: list.public, contact: list.contact, turmas: list.turmas, ...change};
}

/** Turmas da série: uma etiqueta por turma, com excluir e renomear (clique no nome). */
function TurmasEditor({value, onSave, disabled}: {value: string[]; onSave: (turmas: string[]) => Promise<void>; disabled: boolean}) {
  const [adding, setAdding] = useState(''), [editing, setEditing] = useState<number | null>(null), [draft, setDraft] = useState('');
  const same = (a: string, b: string) => a.trim().toLowerCase() === b.trim().toLowerCase();
  const add = async () => {
    const name = adding.trim();
    if (!name || value.some(t => same(t, name))) { setAdding(''); return; }
    await onSave([...value, name]); setAdding('');
  };
  const rename = async (index: number) => {
    const name = draft.trim();
    setEditing(null);
    if (!name || same(name, value[index])) return;
    await onSave(value.some((t, i) => i !== index && same(t, name)) ? value.filter((_, i) => i !== index)
      : value.map((t, i) => i === index ? name : t));
  };
  return <Box sx={{flex: 1}}>
    <Typography fontSize={13} fontWeight={600} mb={.75}>Turmas desta série</Typography>
    <Stack direction="row" gap={.75} flexWrap="wrap" alignItems="center">
      {value.map((t, i) => editing === i
        ? <TextField key={i} size="small" autoFocus value={draft} onChange={e => setDraft(e.target.value)} sx={{width: 140}}
            onBlur={() => rename(i)} onKeyDown={e => { if (e.key === 'Enter') rename(i); if (e.key === 'Escape') setEditing(null); }}
            inputProps={{'aria-label': `Novo nome da turma ${t}`, maxLength: 60}}/>
        : <Chip key={i} label={t} disabled={disabled} onClick={() => { setEditing(i); setDraft(t); }}
            onDelete={() => onSave(value.filter((_, j) => j !== i))} deleteIcon={<DeleteIcon aria-label={`Excluir turma ${t}`}/>}/>)}
      {!value.length && <Typography fontSize={13} color="text.secondary">Nenhuma: os pais escolhem só a série.</Typography>}
      <TextField size="small" placeholder="Nova turma (ex.: B)" value={adding} onChange={e => setAdding(e.target.value)} sx={{width: 170}}
        onKeyDown={e => { if (e.key === 'Enter') add(); }} inputProps={{maxLength: 60, 'aria-label': 'Nova turma'}}/>
      <Button size="small" disabled={disabled || !adding.trim()} onClick={add}>Adicionar</Button>
    </Stack>
    <Typography fontSize={12} color="text.secondary" mt={.5}>Clique no nome para renomear; o ícone exclui. Quem já se identificou continua na lista de responsáveis.</Typography>
  </Box>;
}

function EditListDialog({list, open, onClose, onChange, onError, onDelete}: {list: SchoolList; open: boolean; onClose: () => void;
  onChange: (l: SchoolList) => void; onError: (m: string) => void; onDelete: () => void}) {
  const [school, setSchool] = useState(list.school), [grade, setGrade] = useState(list.grade), [year, setYear] = useState(list.year), [busy, setBusy] = useState(false);
  useEffect(() => { if (open) { setSchool(list.school); setGrade(list.grade); setYear(list.year); } }, [open, list.school, list.grade, list.year]);
  const save = async () => {
    setBusy(true);
    try { onChange((await api.put<SchoolList>(`/school-lists/${list.id}`, listBody(list, {school: school.trim(), grade: grade.trim(), year}))).data); onClose(); }
    catch (e) { onError(apiError(e, 'Não foi possível salvar a lista.')); }
    finally { setBusy(false); }
  };
  return <Dialog open={open} onClose={onClose} maxWidth="xs" fullWidth>
    <DialogTitle>Editar lista</DialogTitle>
    <DialogContent>
      <Stack gap={2} pt={1}>
        <TextField label="Escola" value={school} onChange={e => setSchool(e.target.value)}/>
        <TextField label="Série" required value={grade} onChange={e => setGrade(e.target.value)}/>
        <TextField label="Ano" type="number" value={year} onChange={e => setYear(Number(e.target.value) || year)} inputProps={{min: 2020, max: 2100}}/>
        {list.public && <Alert severity="info">Mudar a escola ou a série muda o link da página dos pais.</Alert>}
      </Stack>
    </DialogContent>
    <DialogActions sx={{justifyContent: 'space-between'}}>
      <Button color="error" onClick={onDelete}>Excluir lista</Button>
      <Box><Button onClick={onClose}>Cancelar</Button>
        <Button variant="contained" disabled={busy || !grade.trim()} onClick={save}>Salvar</Button></Box>
    </DialogActions>
  </Dialog>;
}

function PublishCard({list, onChange, onError, onNotice}: {list: SchoolList; onChange: (l: SchoolList) => void; onError: (m: string) => void; onNotice: (m: string) => void}) {
  const [contact, setContact] = useState(list.contact), [busy, setBusy] = useState(false);
  useEffect(() => { setContact(list.contact); }, [list.id, list.contact]);
  const save = async (publicValue: boolean) => {
    setBusy(true);
    try {
      const r = await api.put<SchoolList>(`/school-lists/${list.id}`, listBody(list, {public: publicValue, contact: contact.trim()}));
      onChange(r.data); onNotice(publicValue ? 'Página publicada.' : 'Publicação salva.');
    } catch (e) { onError(apiError(e, 'Não foi possível salvar a publicação.')); }
    finally { setBusy(false); }
  };
  const saveTurmas = async (turmas: string[]) => {
    setBusy(true);
    try { onChange((await api.put<SchoolList>(`/school-lists/${list.id}`, listBody(list, {turmas}))).data); onNotice('Turmas salvas.'); }
    catch (e) { onError(apiError(e, 'Não foi possível salvar as turmas.')); }
    finally { setBusy(false); }
  };
  const copy = async () => { try { await navigator.clipboard.writeText(list.public_url); onNotice('Link copiado.'); } catch { onError('Não consegui copiar; selecione o link e copie.'); } };
  return <Card sx={{p: 2, mb: 2}}>
    <Stack direction="row" alignItems="center" justifyContent="space-between" gap={1} flexWrap="wrap">
      <Box><Typography fontWeight={700}>Página online para os pais</Typography>
        <Typography fontSize={13} color="text.secondary">Os pais informam o nome do aluno e a turma e vão direto para esta lista. {list.visitors} responsável(is) já se identificaram.</Typography></Box>
      <Stack direction="row" alignItems="center" gap={.5}>
        <Switch checked={list.public} disabled={busy} onChange={e => save(e.target.checked)} inputProps={{'aria-label': 'Publicar página'}}/>
        <Typography fontSize={14} fontWeight={600}>{list.public ? 'Publicada' : 'Não publicada'}</Typography>
      </Stack>
    </Stack>
    <Stack direction={{xs: 'column', md: 'row'}} gap={1.5} mt={1.5}>
      <TurmasEditor value={list.turmas} onSave={saveTurmas} disabled={busy}/>
      <TextField size="small" label="Contato para os pais (dados e dúvidas)" value={contact} onChange={e => setContact(e.target.value)} sx={{flex: 1}}
        helperText="Aparece no aviso de autorização. Ex.: e-mail ou WhatsApp."/>
      <Box><Button variant="outlined" disabled={busy} onClick={() => save(list.public)}>Salvar</Button></Box>
    </Stack>
    {list.public && <Stack direction={{xs: 'column', sm: 'row'}} gap={1} alignItems={{sm: 'center'}} mt={1.5}>
      <Typography fontSize={14} sx={{wordBreak: 'break-all'}}>Link para o grupo: <b>{list.public_url}</b></Typography>
      <Button size="small" onClick={copy}>Copiar link</Button>
      <Button size="small" component="a" href={list.public_url} target="_blank" rel="noopener">Abrir página</Button>
    </Stack>}
    {list.public && /localhost|127\.0\.0\.1/.test(list.public_url) && <Alert severity="info" sx={{mt: 1.5}}>
      O link ainda aponta para este computador. Quando o sistema estiver online, defina APP_PUBLIC_URL no .env com o seu domínio.</Alert>}
  </Card>;
}

export function SchoolListEditor() {
  const {id} = useParams();
  const navigate = useNavigate();
  const confirm = useConfirm();
  const [list, setList] = useState<SchoolList | null>(null), [error, setError] = useState(''), [notice, setNotice] = useState('');
  const [section, setSection] = useState<SchoolSection>('coletivo'), [paste, setPaste] = useState(''), [busy, setBusy] = useState(false);
  const [progress, setProgress] = useState<{done: number; total: number} | null>(null);
  const [editOpen, setEditOpen] = useState(false);
  const [filter, setFilter] = useState<'all' | 'missing' | 'noprice' | 'nolink'>('all');
  const apply = (l: SchoolList) => setList(l);
  const load = useCallback(async () => {
    try { apply((await api.get<SchoolList>(`/school-lists/${id}`)).data); setError(''); }
    catch (e) { setError(apiError(e, 'Não foi possível carregar a lista.')); }
  }, [id]);
  useEffect(() => { load(); }, [load]);
  // Enquanto alguma busca de equivalentes está na fila, recarrega a cada 10 s para mostrar as sugestões.
  const searching = Boolean(list?.items.some(i => i.search && (i.search.status === 'queued' || i.search.status === 'running')));
  useEffect(() => {
    if (!searching) return;
    const timer = window.setInterval(() => { load(); }, 10000);
    return () => window.clearInterval(timer);
  }, [searching, load]);
  if (!list) return <><Feedback error={error} onRetry={load} onClose={() => setError('')}/><Loading show={!error}/></>;

  const inSection = list.items.filter(i => i.section === section);
  const FILTERS: [typeof filter, string, (i: SchoolItem) => boolean][] = [
    ['all', 'Todos', () => true], ['missing', 'Faltam produto', i => !i.options.length],
    ['noprice', 'Sem preço', i => i.options.some(noPrice)], ['nolink', 'Sem link', i => i.options.some(needsLink)]];
  const items = inSection.filter(FILTERS.find(f => f[0] === filter)![2]);
  const done = list.items.filter(i => i.options.length).length;
  const noLink = list.items.reduce((a, i) => a + i.options.filter(needsLink).length, 0);
  /** Leva ao próximo item sem produto (desta parte da lista) e põe o cursor no campo do link. */
  const nextMissing = () => {
    const next = inSection.find(i => !i.options.length);
    if (!next) { setNotice(`Todos os itens do ${SECTION_LABEL[section].toLowerCase()} têm produto.`); return; }
    if (filter !== 'all' && filter !== 'missing') setFilter('missing');
    window.setTimeout(() => {
      document.getElementById(`item-${next.id}`)?.scrollIntoView({behavior: 'smooth', block: 'start'});
      (document.querySelector(`[data-item-link="${next.id}"]`) as HTMLElement | null)?.focus({preventScroll: true});
    }, 50);
  };
  const importItems = async () => {
    setBusy(true);
    try {
      const r = await api.post<SchoolList & {imported: number}>(`/school-lists/${list.id}/items/import`, {section, text: paste});
      apply(r.data); setPaste(''); setNotice(`${r.data.imported} item(ns) adicionados.`);
    } catch (e) { setError(apiError(e, 'Não foi possível importar os itens.')); }
    finally { setBusy(false); }
  };
  const refreshAll = async () => {
    const options = list.items.flatMap(i => i.options);
    const unique = [...new Map(options.map(o => [o.product_id, o])).values()];
    setProgress({done: 0, total: unique.length});
    let failed = 0;
    for (const [n, option] of unique.entries()) {
      try { await readProduct(option); } catch { failed++; }
      setProgress({done: n + 1, total: unique.length});
    }
    setProgress(null); await load();
    setNotice(failed ? `Preços atualizados. ${failed} produto(s) não puderam ser lidos.` : 'Todos os preços foram atualizados.');
  };
  const linkAll = async () => {
    const options = list.items.flatMap(i => i.options).filter(needsLink);
    const unique = [...new Map(options.map(o => [o.product_id, o])).values()];
    setProgress({done: 0, total: unique.length});
    let failed = 0;
    for (const [n, option] of unique.entries()) {
      if (await readWithLink(option).catch(() => 'erro')) failed++;
      setProgress({done: n + 1, total: unique.length});
    }
    setProgress(null); await load();
    setNotice(failed ? `Links gerados. ${failed} produto(s) ficaram sem link: confira se você está logado como afiliado no Chrome.` : 'Todos os links de afiliado foram gerados.');
  };
  const download = async () => {
    try {
      const r = await api.get(`/school-lists/${list.id}/page.html`, {responseType: 'blob'});
      const href = URL.createObjectURL(r.data as Blob);
      const a = document.createElement('a');
      a.href = href; a.download = `orcamento-${list.grade}-${list.year}.html`.toLowerCase().replace(/\s+/g, '-');
      a.click(); setTimeout(() => URL.revokeObjectURL(href), 2000);
    } catch (e) { setError(apiError(e, 'Não foi possível gerar a página.')); }
  };
  const removeList = async () => {
    if (!await confirm.ask('Excluir lista?', `A lista de ${list.grade} ${list.year} e os itens saem do Autopost. Os produtos continuam em Produtos.`, 'Excluir lista')) return;
    try { await api.delete(`/school-lists/${list.id}`); navigate('/school-lists'); } catch (e) { setError(apiError(e, 'Não foi possível excluir.')); }
  };

  return <>
    <PageHeader title={`${list.grade} · ${list.year}`} description={<>{list.school || 'Escola não informada'} · <Link to="/school-lists">todas as listas</Link></>}
      actions={<>
        <Button onClick={() => setEditOpen(true)}>Editar lista</Button>
        <Button variant="outlined" disabled={Boolean(progress)} onClick={refreshAll}>Atualizar todos os preços</Button>
        <Button variant="contained" onClick={download}>Baixar página de orçamento</Button>
      </>}/>
    <Feedback error={error} notice={notice} onClose={() => { setError(''); setNotice(''); }}/>
    {progress && <Box mb={2}><Typography fontSize={13} mb={.5}>Lendo no seu Chrome: {progress.done} de {progress.total}</Typography>
      <LinearProgress variant="determinate" value={progress.total ? progress.done * 100 / progress.total : 0}/></Box>}
    <Card sx={{p: 2, mb: 2}}>
      <Box mb={1.5}>
        <Stack direction="row" justifyContent="space-between" alignItems="baseline" gap={1} flexWrap="wrap" mb={.5}>
          <Typography fontWeight={700}>{done} de {list.items.length} itens com produto</Typography>
          <Typography fontSize={13} color="text.secondary">{[noLink && `${noLink} sem link`, (list.no_price ?? 0) > 0 && `${list.no_price} sem preço`].filter(Boolean).join(' · ') || 'tudo com link e preço'}</Typography>
        </Stack>
        <LinearProgress variant="determinate" value={list.items.length ? done * 100 / list.items.length : 0} sx={{height: 8, borderRadius: 4}}/>
      </Box>
      <Stack direction={{xs: 'column', md: 'row'}} gap={2} justifyContent="space-between">
        <Box><Typography fontWeight={700}>Coletivo</Typography><Typography fontSize={14}>{range(list.totals.coletivo)}</Typography></Box>
        <Box><Typography fontWeight={700}>Individual</Typography><Typography fontSize={14}>{range(list.totals.individual)}</Typography></Box>
        <Box><Typography fontWeight={700}>Conferência automática</Typography>
          <Typography fontSize={14}>{list.refresh_times ? `Todo dia às ${list.refresh_times}` : `A cada ${list.refresh_hours} h`}, pela extensão · {ago(list.oldest_capture).replace('conferido', 'mais antigo')}</Typography></Box>
      </Stack>
      {(list.no_price ?? 0) > 0 && <Alert severity="error" sx={{mt: 1.5}}
        action={<Button color="inherit" size="small" disabled={Boolean(progress)} onClick={refreshAll}>Ler de novo</Button>}>
        {list.no_price} opção(ões) sem preço (R$ 0,00 ou ainda não lida): ficam fora da página dos pais e do total até uma leitura boa.</Alert>}
      {(list.missing_links > 0 || list.broken_links > 0 || list.empty_items > 0 || list.unavailable > 0) && <Alert severity="warning" sx={{mt: 1.5}}
        action={(list.missing_links > 0 || list.broken_links > 0) ? <Button color="inherit" size="small" disabled={Boolean(progress)} onClick={linkAll}>Gerar links que faltam</Button> : undefined}>
        {list.empty_items > 0 && `${list.empty_items} item(ns) ainda sem produto. `}
        {list.missing_links > 0 && `${list.missing_links} opção(ões) sem link de afiliado: na página dos pais elas usam o link comum, sem comissão. `}
        {list.broken_links > 0 && `${list.broken_links} link(s) de afiliado não abriram o produto na última conferência. `}
        {list.unavailable > 0 && `${list.unavailable} opção(ões) indisponíveis no Mercado Livre: saem da página dos pais e o Autopost procura substitutos.`}
      </Alert>}
      {list.suggestions > 0 && <Alert severity="info" sx={{mt: 1.5}}>{list.suggestions} item(ns) com sugestões de equivalentes ou de um produto mais barato. Confira em cada item.</Alert>}
    </Card>
    <PublishCard list={list} onChange={apply} onError={setError} onNotice={setNotice}/>
    <Tabs value={section} onChange={(_, v) => setSection(v)} sx={{mb: 2}}>
      {(['coletivo', 'individual'] as SchoolSection[]).map(s => <Tab key={s} value={s}
        label={`${SECTION_LABEL[s]} (${list.items.filter(i => i.section === s).length})`}/>)}
    </Tabs>
    <Card sx={{p: 2, mb: 2}}>
      <Typography fontWeight={600} mb={1}>Adicionar itens ao {section}</Typography>
      <TextField multiline minRows={3} fullWidth value={paste} onChange={e => setPaste(e.target.value)}
        placeholder={'Cole a lista da escola, um item por linha. Ex.:\n2 Colas brancas 90 g\nFolhas de ofício | 500 folhas'}/>
      <Box mt={1}><Button variant="contained" disabled={busy || !paste.trim()} onClick={importItems}>Adicionar itens</Button></Box>
    </Card>
    {inSection.length > 0 && <Stack direction="row" gap={.75} alignItems="center" flexWrap="wrap" mb={1.5}
      sx={{position: 'sticky', top: 0, zIndex: 2, py: 1, bgcolor: tokens.paper}}>
      {FILTERS.map(([key, label, test]) => { const n = inSection.filter(test).length;
        return <Chip key={key} label={key === 'all' ? `${label} (${n})` : `${label} (${n})`} color={filter === key ? 'primary' : 'default'}
          variant={filter === key ? 'filled' : 'outlined'} disabled={key !== 'all' && !n} onClick={() => setFilter(key)}/>; })}
      <Box flex={1}/>
      <Button size="small" variant="contained" disabled={!inSection.some(i => !i.options.length)} onClick={nextMissing}>Próximo que falta</Button>
    </Stack>}
    {!inSection.length && <Empty text="Nenhum item nesta parte da lista ainda."/>}
    {inSection.length > 0 && !items.length && <Empty text="Nenhum item com esse filtro. Escolha Todos."/>}
    <Stack gap={1.5}>
      {items.map(item => <ItemCard key={item.id} list={list} item={item} onChange={apply} onError={setError} onNotice={setNotice}/>)}
    </Stack>
    <Box mt={4}><Button color="error" onClick={removeList}>Excluir esta lista</Button></Box>
    <EditListDialog list={list} open={editOpen} onClose={() => setEditOpen(false)} onChange={apply} onError={setError}
      onDelete={() => { setEditOpen(false); removeList(); }}/>
    {confirm.dialog}
  </>;
}


// ------------------------------------------------------------------ produtos das listas (todos juntos)

function useSharedProducts() {
  const [products, setProducts] = useState<SharedProduct[]>([]), [loading, setLoading] = useState(true), [error, setError] = useState('');
  const load = useCallback(async () => {
    setLoading(true);
    try { setProducts((await api.get<SharedProduct[]>('/school-lists/products')).data); setError(''); }
    catch (e) { setError(apiError(e, 'Não foi possível carregar os produtos.')); }
    finally { setLoading(false); }
  }, []);
  useEffect(() => { load(); }, [load]);
  return {products, loading, error, setError, load};
}

const usesText = (p: SharedProduct) => p.uses.map(u => `${u.school || 'escola'} ${u.grade}: ${u.item_name}`).join(' · ');

/** Escolhe um produto já usado em outra lista (o mesmo cadastro: uma leitura vale para todas). */
function SharedProductPicker({open, item, onClose, onPick}: {open: boolean; item?: SchoolItem; onClose: () => void; onPick: (p: SharedProduct) => void}) {
  const [all, setAll] = useState<SharedProduct[]>([]), [q, setQ] = useState(''), [everything, setEverything] = useState(false);
  useEffect(() => { if (open) { setQ(''); setEverything(false); api.get<SharedProduct[]>('/school-lists/products').then(r => setAll(r.data)).catch(() => setAll([])); } }, [open]);
  const words = plainText(q).split(/\s+/).filter(Boolean);
  // Parecidos com o item primeiro: mesmo nome de item em outra lista vale mais; depois, palavras do item no título.
  const want = item ? keyWords(`${item.name} ${item.color}`) : [];
  const score = (p: SharedProduct) => {
    if (!item) return 0;
    const same = p.uses.some(u => plainText(u.item_name) === plainText(item.name)) ? 10 : 0;
    const text = plainText(`${p.title} ${p.uses.map(u => u.item_name).join(' ')}`);
    return same + want.filter(w => text.includes(w)).length;
  };
  const inItem = new Set(item?.options.map(o => o.product_id) ?? []);      // já é opção deste item: não oferece de novo
  const scored = all.filter(p => !inItem.has(p.product_id)).map(p => ({p, s: score(p)}))
    .filter(({p}) => words.every(w => plainText(`${p.title} ${usesText(p)}`).includes(w)));
  const near = scored.filter(x => x.s > 0).sort((a, b) => b.s - a.s);
  const shown = (item && !everything && !words.length && near.length ? near : scored.sort((a, b) => b.s - a.s)).slice(0, 50).map(x => x.p);
  return <Dialog open={open} onClose={onClose} maxWidth="sm" fullWidth>
    <DialogTitle>Usar produto de outra lista</DialogTitle>
    <DialogContent>
      <TextField fullWidth size="small" autoFocus placeholder="Buscar pelo nome do produto ou do item" value={q} onChange={e => setQ(e.target.value)} sx={{my: 1}}/>
      {item && !words.length && near.length > 0 && <Stack direction="row" justifyContent="space-between" alignItems="center" mb={1}>
        <Typography fontSize={13} color="text.secondary">{everything ? 'Todos os produtos das listas' : `Parecidos com "${item.name}" (${near.length})`}</Typography>
        <Button size="small" onClick={() => setEverything(e => !e)}>{everything ? 'Só os parecidos' : 'Ver todos'}</Button></Stack>}
      {!shown.length && <Typography color="text.secondary" fontSize={14}>Nenhum produto encontrado.</Typography>}
      <Stack gap={1}>{shown.map(p => <Stack key={p.product_id} direction="row" gap={1.25} alignItems="center"
        sx={{p: 1, border: `1px solid ${tokens.line}`, borderRadius: 1.5, cursor: 'pointer', '&:hover': {borderColor: tokens.ink}}} onClick={() => onPick(p)}>
        {p.image_url ? <Box component="img" src={p.image_url} alt="" sx={{width: 44, height: 44, objectFit: 'contain', flexShrink: 0}}/> : <Box sx={{width: 44, height: 44, bgcolor: tokens.paper, flexShrink: 0}}/>}
        <Box minWidth={0} flex={1}>
          <Typography fontSize={14} fontWeight={600} noWrap>{p.title || p.original_url}</Typography>
          <Typography fontSize={12} color="text.secondary" noWrap>{usesText(p)}</Typography>
        </Box>
        <Typography fontWeight={700} fontSize={14}>{p.price != null && p.price > 0 ? brl(p.price) : 'sem preço'}</Typography>
      </Stack>)}</Stack>
    </DialogContent>
    <DialogActions><Button onClick={onClose}>Cancelar</Button></DialogActions>
  </Dialog>;
}

function ReplaceDialog({product, onClose, onDone}: {product: SharedProduct | null; onClose: () => void; onDone: (m: string) => void}) {
  const [url, setUrl] = useState(''), [busy, setBusy] = useState(false), [error, setError] = useState('');
  useEffect(() => { setUrl(''); setError(''); }, [product]);
  const save = async () => {
    if (!product) return;
    setBusy(true); setError('');
    try {
      const r = await api.post<{replaced: number; product_id: number}>(`/school-lists/products/${product.product_id}/replace`, {url: url.trim()});
      const lists = (await api.get<SharedProduct[]>('/school-lists/products')).data;
      const fresh = lists.find(p => p.product_id === r.data.product_id);
      const warning = fresh ? await readWithLink({...fresh, slot: 0, label: '', buy_qty: 1, qty_auto: true, auto_qty: null, qty_note: '', watch: true, auto: false}).catch(e => apiError(e, 'erro na leitura')) : '';
      onDone(`Produto trocado em ${r.data.replaced} opção(ões).${warning ? ' ' + warning : ''}`);
    } catch (e) { setError(apiError(e, 'Não foi possível trocar.')); }
    finally { setBusy(false); }
  };
  return <Dialog open={Boolean(product)} onClose={onClose} maxWidth="sm" fullWidth>
    <DialogTitle>Trocar em todas as listas</DialogTitle>
    <DialogContent>
      {error && <Alert severity="error" sx={{mb: 1.5}}>{error}</Alert>}
      <Typography fontSize={14} mb={1.5}>Hoje: <b>{product?.title}</b>, usado em {product?.uses.length} opção(ões): {product ? usesText(product) : ''}.</Typography>
      <TextField fullWidth size="small" label="Link do novo produto no Mercado Livre" value={url} onChange={e => setUrl(e.target.value)}
        helperText="A quantidade e o nome de cada opção continuam os mesmos. O novo produto é lido e ganha o link de afiliado."/>
    </DialogContent>
    <DialogActions><Button onClick={onClose}>Cancelar</Button>
      <Button variant="contained" disabled={busy || !/^https?:\/\//.test(url.trim())} onClick={save}>{busy ? 'Trocando…' : 'Trocar em todas'}</Button></DialogActions>
  </Dialog>;
}

export function SchoolProductsPage() {
  const {products, loading, error, setError, load} = useSharedProducts();
  const [notice, setNotice] = useState(''), [q, setQ] = useState(''), [replacing, setReplacing] = useState<SharedProduct | null>(null);
  const [progress, setProgress] = useState<{done: number; total: number} | null>(null);
  const sel = useSelection();
  const words = q.toLowerCase().split(/\s+/).filter(Boolean);
  const shown = products.filter(p => words.every(w => `${p.title} ${usesText(p)}`.toLowerCase().includes(w)));
  const ids = shown.map(p => p.product_id);
  const readMany = async (list: SharedProduct[], withLink: boolean) => {
    setProgress({done: 0, total: list.length});
    let failed = 0;
    for (const [n, p] of list.entries()) {
      const option = {...p, slot: 0, label: '', buy_qty: 1, qty_auto: true, auto_qty: null, qty_note: '', watch: true, auto: false};
      try { if (withLink) { if (await readWithLink(option)) failed++; } else await readProduct(option); } catch { failed++; }
      setProgress({done: n + 1, total: list.length});
    }
    setProgress(null); await load();
    setNotice(failed ? `Pronto. ${failed} produto(s) não puderam ser lidos.` : `Pronto: ${list.length} produto(s) atualizados em todas as listas.`);
  };
  const stale = (p: SharedProduct) => !p.captured_at || Date.now() - new Date(p.captured_at).getTime() > 3 * 3600_000;
  return <>
    <PageHeader title="Produtos das listas" description={<>Cada produto aparece uma vez, mesmo que esteja em várias listas. Atualizar aqui atualiza todas as listas que usam o produto. <Link to="/school-lists">Voltar às listas</Link></>}
      actions={<>
        <Button variant="outlined" disabled={Boolean(progress) || !products.length} onClick={() => readMany(products.filter(stale), false)}>Atualizar os desatualizados</Button>
        <Button variant="contained" disabled={Boolean(progress) || !products.length} onClick={() => readMany(products, false)}>Atualizar todos os preços</Button>
      </>}/>
    <Feedback error={error} notice={notice} onRetry={load} onClose={() => { setError(''); setNotice(''); }}/>
    {progress && <Box mb={2}><Typography fontSize={13} mb={.5}>Lendo no seu Chrome: {progress.done} de {progress.total}</Typography>
      <LinearProgress variant="determinate" value={progress.total ? progress.done * 100 / progress.total : 0}/></Box>}
    <Alert severity="info" sx={{mb: 2}}>O preço é lido no seu Chrome, na página do produto. O Mercado Livre pode mostrar valores diferentes conforme o CEP, a conta logada e os cupons de cada pessoa,
      e a página de catálogo (/p/MLB…) troca o vendedor mais barato ao longo do dia. "Atualizar os desatualizados" lê só os que têm mais de 3 h.</Alert>
    <Stack direction={{xs: 'column', sm: 'row'}} gap={1.5} mb={1} alignItems={{sm: 'center'}}>
      <TextField size="small" label="Buscar produto, escola ou item" value={q} onChange={e => setQ(e.target.value)} sx={{minWidth: 300}}/>
      <Box flex={1}/>
      <Typography color="text.secondary" fontSize={14}>{shown.length} produto(s)</Typography>
    </Stack>
    <SelectAll total={ids.length} selected={ids.filter(id => sel.has(id)).length} onAll={() => sel.setAll([...new Set([...sel.ids, ...ids])])}
      onNone={() => sel.setAll(sel.ids.filter(id => !ids.includes(id)))}/>
    <Loading show={loading}/>
    {!loading && !products.length && <Empty text="Nenhum produto nas listas ainda."/>}
    <Stack gap={1.25}>{shown.map(p => <Card key={p.product_id} sx={{p: 1.75}}>
      <Stack direction={{xs: 'column', md: 'row'}} gap={1.5}>
        <Stack direction="row" gap={1.25} flex={1} minWidth={0}>
          <Checkbox checked={sel.has(p.product_id)} onChange={() => sel.toggle(p.product_id)} inputProps={{'aria-label': `Selecionar ${p.title}`}} sx={{alignSelf: 'flex-start'}}/>
          {p.image_url ? <Box component="img" src={p.image_url} alt="" sx={{width: 72, height: 72, objectFit: 'contain', borderRadius: 1.5, border: `1px solid ${tokens.line}`, flexShrink: 0, bgcolor: '#fff'}}/>
            : <Box sx={{width: 72, height: 72, borderRadius: 1.5, bgcolor: tokens.paper, flexShrink: 0}}/>}
          <Box minWidth={0}>
            <Typography fontWeight={650} fontSize={14.5}>{p.title || 'Aguardando leitura do produto'}</Typography>
            <PriceTag price={p.price} original={p.original_price} note={p.price_note} size="sm"/>
            <PaymentNote note={p.price_note} regular={p.regular_price} price={p.price}/>
            {p.coupon && <Typography fontSize={12.5} fontWeight={700} color="success.dark">🎟️ {p.coupon}</Typography>}
            <Meta items={[ago(p.captured_at), `${p.uses.length} uso(s)`]}/>
            <Stack direction="row" gap={.5} flexWrap="wrap" mt={.75}>
              {p.uses.map(u => <Chip key={`${u.item_id}-${u.slot}`} size="small" variant="outlined" component={Link} to={`/school-lists/${u.list_id}`} clickable
                label={`${u.school || 'escola'} · ${u.grade}: ${u.item_name} (${u.label})`}/>)}
            </Stack>
            {p.unavailable && <Chip size="small" color="error" label="Indisponível no ML" sx={{mt: .75}}/>}
            {p.errors.map(e => <Typography key={e} fontSize={12.5} color="error.main" mt={.5}>Última conferência: {e}</Typography>)}
          </Box>
        </Stack>
        <Stack direction={{xs: 'row', md: 'column'}} gap={.75} flexWrap="wrap" alignItems={{md: 'flex-end'}}>
          <Button size="small" variant={stale(p) ? 'contained' : 'outlined'} disabled={Boolean(progress)} onClick={() => readMany([p], false)}>Ler agora</Button>
          <Button size="small" component="a" href={p.original_url} target="_blank" rel="noopener">Abrir no ML</Button>
          <Button size="small" disabled={Boolean(progress)} onClick={() => setReplacing(p)}>Trocar em todas as listas</Button>
        </Stack>
      </Stack>
    </Card>)}</Stack>
    <BulkBar count={sel.count} noun="produto(s) selecionado(s)" onClear={sel.clear}>
      <Button variant="outlined" disabled={Boolean(progress)} onClick={() => readMany(products.filter(p => sel.has(p.product_id)), false)}>Atualizar preços</Button>
      <Button variant="outlined" disabled={Boolean(progress)} onClick={() => readMany(products.filter(p => sel.has(p.product_id)), true)}>Atualizar e gerar links que faltam</Button>
    </BulkBar>
    <ReplaceDialog product={replacing} onClose={() => setReplacing(null)} onDone={m => { setReplacing(null); setNotice(m); load(); }}/>
  </>;
}
