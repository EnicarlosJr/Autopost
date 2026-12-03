import {useCallback, useEffect, useState} from 'react';
import {Link} from 'react-router-dom';
import {Alert, Autocomplete, Box, Button, Card, CardContent, Checkbox, Chip, Dialog, DialogActions, DialogContent, DialogTitle, FormControlLabel,
  Grid, MenuItem, Stack, Switch, Tab, Tabs, TextField, Typography} from '@mui/material';
import {api, apiError, getPage} from '../services/api';
import {extensionStatus} from '../services/sender';
import {timeAgo} from '../labels';
import {Empty, Feedback, LoadMore, Loading} from '../components/Feedback';
import {Meta, PageHeader} from '../components/Ui';
import {BulkBar, MultiPick, SelectAll, SelectMatching, eachItem, fetchAllIds, inBatches, useConfirm, useSelection} from '../components/Bulk';
import {GroupPicker, useGroupNames} from '../components/Fields';
import {DeleteIcon} from '../components/Icons';

type Account = {configured: boolean; status: 'none' | 'code_sent' | 'password' | 'connected'; phone: string; display_name: string};
type Dialog_ = {peer: string; title: string; username: string; broadcast: boolean};
type Source = {id: number; kind: 'public' | 'private' | 'whatsapp'; channel: string; title: string; groups: string[]; active: boolean; max_per_day: number;
  gap_minutes: number; start_hour: number; end_hour: number; block_words: string; last_checked_at: string | null; last_error: string; last_result: string;
  last_24h: Record<string, number>; mode: 'instant' | 'daily'};
type Today = {group: string; ready: number; queued_today: number; sources: string[]; next_slot: string | null; max_per_day: number;
  gap_minutes: number; start_hour: number; end_hour: number};
type Item = {id: number; source_id: number; source: string; text: string; link: string; product_url: string; status: string; detail: string;
  attempts: number; product_id: number | null; publication_ids: number[]; created_at: string};
type Draft = Omit<Source, 'id' | 'last_checked_at' | 'last_error' | 'last_result' | 'last_24h'> & {id?: number};

const EMPTY: Draft = {kind: 'public', channel: '', title: '', groups: [], active: true, max_per_day: 20, gap_minutes: 15, start_hour: 8, end_hour: 22,
  block_words: 'réplica\nusado\nrecondicionado', mode: 'daily'};
const STATUS: Record<string, [string, 'default' | 'success' | 'warning' | 'error' | 'info']> = {
  waiting: ['Esperando leitura', 'info'], capturing: ['Lendo no Chrome', 'info'], ready: ['Esperando horário do grupo', 'info'], queued: ['Na fila do WhatsApp', 'success'],
  skipped: ['Não copiada', 'default'], failed: ['Falhou', 'error']};
const HOURS = Array.from({length: 25}, (_, h) => h);

function AccountCard({onChange}: {onChange: () => void}) {
  const [account, setAccount] = useState<Account | null>(null), [phone, setPhone] = useState(''), [code, setCode] = useState('');
  const [password, setPassword] = useState(''), [busy, setBusy] = useState(false), [error, setError] = useState('');
  const confirm = useConfirm();
  const load = useCallback(() => api.get<Account>('/telegram/account').then(r => setAccount(r.data)).catch(() => {}), []);
  useEffect(() => { load(); }, [load]);
  const call = async (run: () => Promise<{data: Account}>) => {
    setBusy(true); setError('');
    try { setAccount((await run()).data); setCode(''); setPassword(''); onChange(); }
    catch (e) { setError(apiError(e, 'O Telegram não aceitou.')); }
    finally { setBusy(false); }
  };
  const disconnect = async () => {
    if (!await confirm.ask('Desconectar a conta do Telegram?', 'Os canais privados param de ser lidos. Os públicos continuam.', 'Desconectar')) return;
    call(() => api.delete('/telegram/account'));
  };
  if (!account) return null;
  return <Card variant="outlined" sx={{mb: 3}}><CardContent>
    <Typography variant="h6" fontWeight={700}>Sua conta do Telegram</Typography>
    <Typography variant="body2" color="text.secondary" mb={1.5}>Só é preciso para canais e grupos privados (os públicos são lidos pela página
      t.me/s, sem login). A conta é usada só para ler: o Autopost nunca envia nada pelo Telegram.</Typography>
    {error && <Alert severity="error" sx={{mb: 1.5}}>{error}</Alert>}
    {!account.configured ? <Alert severity="info">Para conectar, crie um aplicativo em my.telegram.org (API development tools) e coloque
      TELEGRAM_API_ID e TELEGRAM_API_HASH no .env do servidor. Depois rode docker compose up --build -d.</Alert>
    : account.status === 'connected' ? <Stack direction="row" alignItems="center" gap={2} flexWrap="wrap">
        <Chip color="success" label={`Conectada: ${account.display_name || account.phone}`}/>
        <Button size="small" color="error" onClick={disconnect}>Desconectar</Button></Stack>
    : account.status === 'none' ? <Stack direction={{xs: 'column', sm: 'row'}} gap={1.5}>
        <TextField size="small" label="Seu telefone do Telegram" placeholder="+55 11 99999-9999" value={phone} onChange={e => setPhone(e.target.value)}/>
        <Button variant="contained" disabled={busy || phone.replace(/\D/g, '').length < 10}
          onClick={() => call(() => api.post('/telegram/account/code', {phone}))}>Receber código</Button></Stack>
    : <Stack direction={{xs: 'column', sm: 'row'}} gap={1.5} alignItems={{sm: 'center'}}>
        {account.status === 'code_sent'
          ? <TextField size="small" label="Código que chegou no Telegram" value={code} onChange={e => setCode(e.target.value)}/>
          : <TextField size="small" type="password" label="Senha de duas etapas" value={password} onChange={e => setPassword(e.target.value)}/>}
        <Button variant="contained" disabled={busy || (!code && !password)}
          onClick={() => call(() => api.post('/telegram/account/confirm', {code, password}))}>Conectar</Button>
        <Button disabled={busy} onClick={() => call(() => api.delete('/telegram/account'))}>Começar de novo</Button></Stack>}
    {confirm.dialog}
  </CardContent></Card>;
}

function SourceDialog({draft, onClose, onSaved, onError}: {draft: Draft | null; onClose: () => void; onSaved: (t: string) => void; onError: (t: string) => void}) {
  const [value, setValue] = useState<Draft | null>(draft), [busy, setBusy] = useState(false);
  const [dialogs, setDialogs] = useState<Dialog_[] | null>(null), [dialogError, setDialogError] = useState('');
  const groups = useGroupNames();
  useEffect(() => setValue(draft), [draft]);
  useEffect(() => {
    if (value?.kind !== 'private' || dialogs) return;
    api.get<Dialog_[]>('/telegram/dialogs').then(r => setDialogs(r.data)).catch(e => setDialogError(apiError(e, 'Não consegui listar seus canais.')));
  }, [value?.kind, dialogs]);
  if (!value) return null;
  const set = (patch: Partial<Draft>) => setValue({...value, ...patch});
  const save = async () => {
    setBusy(true);
    try {
      const {id, ...body} = value;
      if (id) await api.put(`/telegram/sources/${id}`, body); else await api.post('/telegram/sources', body);
      onSaved(id ? 'Canal atualizado.' : 'Canal adicionado. A partir de agora, cada oferta nova dele entra na fila do WhatsApp.');
    } catch (e) { onError(apiError(e, 'Não foi possível salvar o canal.')); }
    finally { setBusy(false); }
  };
  const picked = dialogs?.find(d => d.peer === value.channel) ?? null;
  return <Dialog open onClose={onClose} maxWidth="md" fullWidth>
    <DialogTitle>{value.id ? 'Editar canal' : 'Copiar um canal ou grupo'}</DialogTitle>
    <DialogContent><Grid container spacing={2} sx={{pt: 1}}>
      <Grid item xs={12} md={4}><TextField select fullWidth label="Tipo" value={value.kind} disabled={Boolean(value.id)}
        onChange={e => set({kind: e.target.value as Draft['kind'], channel: ''})}>
        <MenuItem value="public">Telegram: canal público</MenuItem><MenuItem value="private">Telegram: privado (sua conta)</MenuItem>
        <MenuItem value="whatsapp">Grupo do WhatsApp</MenuItem></TextField></Grid>
      <Grid item xs={12} md={8}>{value.kind === 'whatsapp'
        ? <GroupPicker value={value.channel} onChange={v => set({channel: v, title: v})} label="Grupo do WhatsApp de origem"
            helperText="Nome exato do grupo, como aparece no WhatsApp. Você precisa participar dele."/>
        : value.kind === 'public'
        ? <TextField fullWidth label="Canal" placeholder="@canaldeofertas ou https://t.me/canaldeofertas" value={value.channel}
            onChange={e => set({channel: e.target.value})}/>
        : <Autocomplete options={dialogs ?? []} loading={!dialogs && !dialogError} value={picked}
            getOptionLabel={d => `${d.title}${d.username ? ` (@${d.username})` : ''}${d.broadcast ? '' : ' · grupo'}`}
            isOptionEqualToValue={(a, b) => a.peer === b.peer}
            onChange={(_, d) => set({channel: d?.peer ?? '', title: d?.title ?? ''})}
            renderInput={p => <TextField {...p} label="Canal ou grupo da sua conta" error={Boolean(dialogError)} helperText={dialogError || undefined}/>}/>}</Grid>
      <Grid item xs={12}><MultiPick label="Grupos do WhatsApp que recebem as ofertas" value={value.groups} onChange={v => set({groups: v})}
        options={groups.map(name => ({name}))} helper="Escolha um grupo cadastrado ou digite o nome exato."/></Grid>
      <Grid item xs={12}><TextField select fullWidth label="Como enviar" value={value.mode} onChange={e => set({mode: e.target.value as Draft['mode']})}
        helperText={value.mode === 'daily'
          ? 'As ofertas do dia ficam prontas e entram nos horários livres de cada grupo (janela, limite e intervalo da agenda do grupo, a mesma das campanhas), a de maior desconto primeiro. O que não couber até o fim do dia é descartado.'
          : 'Cada oferta entra na fila assim que é lida, no ritmo abaixo. O que passar do limite ou cair fora do horário não é copiado.'}>
        <MenuItem value="daily">Como campanha: juntar as ofertas do dia e distribuir nos grupos</MenuItem>
        <MenuItem value="instant">Na hora: cada oferta vai para a fila assim que chega</MenuItem>
      </TextField></Grid>
      <Grid item xs={6} md={3}><TextField fullWidth type="number" label={value.mode === 'daily' ? 'Máximo deste canal por dia em cada grupo' : 'Máximo por dia em cada grupo'}
        value={value.max_per_day} onChange={e => set({max_per_day: Math.max(1, Number(e.target.value) || 1)})}/></Grid>
      {value.mode === 'instant' && <>
      <Grid item xs={6} md={3}><TextField fullWidth type="number" label="Intervalo mínimo (min)" value={value.gap_minutes}
        helperText="Mais uma variação aleatória" onChange={e => set({gap_minutes: Math.max(0, Number(e.target.value) || 0)})}/></Grid>
      <Grid item xs={6} md={3}><TextField select fullWidth label="Envia a partir de" value={value.start_hour}
        onChange={e => set({start_hour: Number(e.target.value)})}>{HOURS.slice(0, 24).map(h => <MenuItem key={h} value={h}>{h}h</MenuItem>)}</TextField></Grid>
      <Grid item xs={6} md={3}><TextField select fullWidth label="Envia até" value={value.end_hour}
        onChange={e => set({end_hour: Number(e.target.value)})}>{HOURS.slice(1).map(h => <MenuItem key={h} value={h}>{h}h</MenuItem>)}</TextField></Grid></>}
      {value.mode === 'daily' && <Grid item xs={12} md={9}><Alert severity="info" sx={{height: '100%'}}>Horário, limite e intervalo de cada grupo ficam em{' '}
        <Link to="/groups">Grupos e nichos</Link>. Ofertas de campanhas, buscas e outros canais dividem a mesma agenda, sem encavalar.</Alert></Grid>}
      <Grid item xs={12} md={8}><TextField fullWidth multiline minRows={3} label="Palavras proibidas na mensagem (uma por linha)" value={value.block_words}
        onChange={e => set({block_words: e.target.value})}/></Grid>
      <Grid item xs={12} md={4}><FormControlLabel control={<Switch checked={value.active} onChange={e => set({active: e.target.checked})}/>} label="Copiando"/></Grid>
      {value.kind === 'whatsapp' && <Grid item xs={12}><Alert severity="warning">A extensão abre este grupo na sua aba do WhatsApp Web
        a cada 5 min para ler as mensagens novas (a conversa aberta na aba muda). Ler grupos de forma automática é contra as regras do
        WhatsApp e soma risco ao seu número. Só o texto e os links são lidos: nome e telefone de quem postou não são guardados.</Alert></Grid>}
      <Grid item xs={12}><Alert severity="info">São copiados links do Mercado Livre, da Shopee e da Amazon. O texto do canal não é usado: a mensagem sai com o seu modelo,
        o seu #publi e o seu link de afiliado (o meli.la é gerado no seu Chrome antes do envio; o da Shopee, pela API oficial; o da Amazon, com a sua tag).
        As mensagens que já estavam no canal ficam de fora.</Alert></Grid>
    </Grid></DialogContent>
    <DialogActions><Button onClick={onClose}>Cancelar</Button>
      <Button variant="contained" disabled={busy || !value.channel.trim() || !value.groups.length} onClick={save}>Salvar</Button></DialogActions>
  </Dialog>;
}

function SourcesTab() {
  const [sources, setSources] = useState<Source[]>([]), [loading, setLoading] = useState(true);
  const [error, setError] = useState(''), [notice, setNotice] = useState(''), [draft, setDraft] = useState<Draft | null>(null);
  const [extension, setExtension] = useState<boolean | null>(null);
  const sel = useSelection(); const confirm = useConfirm();
  const load = useCallback(async () => {
    try { setSources((await api.get<Source[]>('/telegram/sources')).data); setError(''); }
    catch (e) { setError(apiError(e, 'Não foi possível carregar os canais.')); }
    finally { setLoading(false); }
  }, []);
  useEffect(() => { load(); extensionStatus().then(s => setExtension(Boolean(s))); const t = setInterval(load, 20000); return () => clearInterval(t); }, [load]);
  const body = (s: Source, patch: Partial<Draft> = {}) => {
    const {id, last_checked_at, last_error, last_result, last_24h, ...rest} = s; // eslint-disable-line @typescript-eslint/no-unused-vars
    return {...rest, ...patch};
  };
  const check = async (s: Source) => {
    setError(''); setNotice('');
    try {
      const {data} = await api.post<{created: number; error: string; waiting_extension?: boolean}>(`/telegram/sources/${s.id}/check`);
      if (data.error) setError(data.error);
      else if (data.waiting_extension) setNotice(`"${s.title}": a extensão abre o grupo no WhatsApp Web em até 30 segundos.`);
      else setNotice(`"${s.title}": ${data.created} oferta(s) nova(s).`);
    } catch (e) { setError(apiError(e, 'Não foi possível ler o canal.')); }
    load();
  };
  const chosen = sources.filter(s => sel.has(s.id));
  const bulk = async (kind: 'on' | 'off' | 'delete') => {
    if (kind === 'delete' && !await confirm.ask(`Excluir ${chosen.length} canal(is)?`,
      'O histórico das mensagens recebidas desses canais é apagado. As publicações já criadas continuam na Fila.', 'Excluir canais')) return;
    const r = await eachItem(chosen, s => kind === 'delete' ? api.delete(`/telegram/sources/${s.id}`) : api.put(`/telegram/sources/${s.id}`, body(s, {active: kind === 'on'})));
    setNotice(`${r.ok} canal(is) ${kind === 'delete' ? 'excluído(s)' : kind === 'on' ? 'ativado(s)' : 'pausado(s)'}.${r.failed ? ` ${r.failed} falharam.` : ''}`);
    sel.clear(); load();
  };
  return <Box>
    <Stack direction="row" justifyContent="flex-end" mb={2}><Button variant="contained" onClick={() => setDraft({...EMPTY})}>Copiar um canal</Button></Stack>
    {extension === false && <Alert severity="warning" sx={{mb: 2}}>A extensão do Autopost não respondeu. Os produtos só são lidos (e enviados) com o
      Chrome aberto, a extensão instalada e o envio automático ligado.</Alert>}
    <AccountCard onChange={load}/>
    <Feedback error={error} notice={notice} onRetry={load} onClose={() => { setError(''); setNotice(''); }}/>
    <Loading show={loading}/>
    {!loading && !sources.length && <Empty text="Nenhum canal ainda. Adicione um canal do Telegram ou um grupo do WhatsApp para copiar para os seus grupos."/>}
    {sources.length > 0 && <SelectAll total={sources.length} selected={sel.count} onAll={() => sel.setAll(sources.map(s => s.id))} onNone={sel.clear}/>}
    <Stack spacing={2} mt={1}>
      {sources.map(s => <Card key={s.id} variant="outlined" sx={{opacity: s.active ? 1 : .6, borderColor: sel.has(s.id) ? 'primary.main' : undefined}}><CardContent>
        <Stack direction={{xs: 'column', md: 'row'}} justifyContent="space-between" spacing={2}>
          <Checkbox checked={sel.has(s.id)} onChange={() => sel.toggle(s.id)} sx={{alignSelf: 'flex-start', m: -1}} inputProps={{'aria-label': `Selecionar ${s.title}`}}/>
          <Box flex={1} minWidth={0}>
            <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap>
              <Typography variant="h6" fontWeight={700}>{s.title || s.channel}</Typography>
              <Chip size="small" label={s.kind === 'public' ? `@${s.channel}` : s.kind === 'whatsapp' ? 'WhatsApp' : 'Telegram privado'}/>
              {!s.active && <Chip size="small" label="Pausado"/>}
              {(s.last_24h.ready ?? 0) > 0 && <Chip size="small" color="info" label={`${s.last_24h.ready} esperando horário`}/>}
              {(s.last_24h.queued ?? 0) > 0 && <Chip size="small" color="success" label={`${s.last_24h.queued} na fila (24 h)`}/>}
              {(s.last_24h.failed ?? 0) > 0 && <Chip size="small" color="error" label={`${s.last_24h.failed} falha(s)`}/>}
            </Stack>
            <Meta items={s.mode === 'daily'
              ? [`Para ${s.groups.join(', ') || 'nenhum grupo'}`, 'Como campanha: agenda dos grupos', `Até ${s.max_per_day}/dia deste canal por grupo`]
              : [`Para ${s.groups.join(', ') || 'nenhum grupo'}`, `Na hora: até ${s.max_per_day}/dia por grupo`, `Intervalo ${s.gap_minutes} min`,
                `Das ${s.start_hour}h às ${s.end_hour}h`]}/>
            <Typography variant="body2" color={s.last_error ? 'error' : 'text.secondary'} mt={.75}>
              {s.last_error || `Lido ${timeAgo(s.last_checked_at)}${s.last_result ? `: ${s.last_result}` : ''}.`}</Typography>
          </Box>
          <Stack direction="row" spacing={1} alignItems="flex-start" flexWrap="wrap" useFlexGap>
            <Button size="small" variant="outlined" disabled={!s.active} onClick={() => check(s)}>Ler agora</Button>
            <Button size="small" onClick={() => setDraft({...body(s), id: s.id})}>Editar</Button>
          </Stack>
        </Stack>
      </CardContent></Card>)}
    </Stack>
    <SourceDialog draft={draft} onClose={() => setDraft(null)} onSaved={t => { setDraft(null); setNotice(t); load(); }} onError={setError}/>
    <BulkBar count={sel.count} noun="canal(is) selecionado(s)" onClear={sel.clear}>
      <Button size="small" variant="outlined" onClick={() => bulk('on')}>Ativar</Button>
      <Button size="small" variant="outlined" onClick={() => bulk('off')}>Pausar</Button>
      <Button size="small" variant="outlined" startIcon={<DeleteIcon/>} onClick={() => bulk('delete')}>Excluir</Button>
    </BulkBar>
    {confirm.dialog}
  </Box>;
}

function ItemsTab() {
  const [items, setItems] = useState<Item[]>([]), [total, setTotal] = useState(0), [status, setStatus] = useState('');
  const [loading, setLoading] = useState(true), [more, setMore] = useState(false), [error, setError] = useState(''), [notice, setNotice] = useState('');
  const sel = useSelection();
  const params = {status: status || undefined};
  const load = useCallback(async (offset = 0) => {
    try {
      const page = await getPage<Item>('/telegram/items', {status: status || undefined, limit: 50, offset});
      setItems(old => offset ? [...old, ...page.items] : page.items); setTotal(page.total); setError('');
    } catch (e) { setError(apiError(e, 'Não foi possível carregar as mensagens.')); }
    finally { setLoading(false); setMore(false); }
  }, [status]);
  useEffect(() => { setLoading(true); sel.clear(); load(); }, [load]); // eslint-disable-line react-hooks/exhaustive-deps
  const act = async (kind: 'retry' | 'ignore') => {
    const r = await inBatches(sel.ids, chunk => api.post(`/telegram/items/${kind}`, {ids: chunk}));
    setNotice(kind === 'retry' ? `${r.updated ?? 0} mensagem(ns) de volta para a leitura.` : `${r.updated ?? 0} mensagem(ns) ignorada(s).`);
    sel.clear(); load();
  };
  const pageIds = items.map(i => i.id);
  return <Box>
    <Stack direction="row" gap={2} alignItems="center" flexWrap="wrap" mb={2}>
      <TextField select size="small" label="Situação" value={status} onChange={e => setStatus(e.target.value)} sx={{minWidth: 220}}>
        <MenuItem value="">Todas</MenuItem>
        {Object.entries(STATUS).map(([k, [label]]) => <MenuItem key={k} value={k}>{label}</MenuItem>)}
      </TextField>
      <Typography variant="body2" color="text.secondary">{total} mensagem(ns)</Typography>
    </Stack>
    <Feedback error={error} notice={notice} onRetry={() => load()} onClose={() => { setError(''); setNotice(''); }}/>
    <Loading show={loading}/>
    {!loading && !items.length && <Empty text="Nenhuma oferta recebida ainda."/>}
    {items.length > 0 && <SelectAll total={items.length} selected={pageIds.filter(sel.has).length} onAll={() => sel.add(pageIds)} onNone={sel.clear}/>}
    <SelectMatching pageCount={items.length} pageSelected={items.length > 0 && pageIds.every(sel.has)} selected={sel.count} total={total} noun="mensagens"
      onSelectAll={async () => sel.setAll(await fetchAllIds('/telegram/items', params))} onClear={sel.clear}/>
    <Stack spacing={1.25}>
      {items.map(i => { const [label, color] = STATUS[i.status] ?? [i.status, 'default'];
        return <Card key={i.id} variant="outlined" sx={{borderColor: sel.has(i.id) ? 'primary.main' : undefined}}><CardContent sx={{py: 1.5, '&:last-child': {pb: 1.5}}}>
          <Stack direction="row" gap={1.5} alignItems="flex-start">
            <Checkbox checked={sel.has(i.id)} onChange={() => sel.toggle(i.id)} sx={{m: -1}} inputProps={{'aria-label': 'Selecionar mensagem'}}/>
            <Box flex={1} minWidth={0}>
              <Stack direction="row" gap={1} alignItems="center" flexWrap="wrap">
                <Chip size="small" color={color} label={label}/>
                <Typography variant="caption" color="text.secondary">{i.source} · {timeAgo(i.created_at)}</Typography>
                {i.product_id && <Button size="small" component={Link} to="/queue">Ver na Fila</Button>}
              </Stack>
              <Typography variant="body2" mt={.75} sx={{whiteSpace: 'pre-line', overflow: 'hidden', display: '-webkit-box', WebkitLineClamp: 3, WebkitBoxOrient: 'vertical'}}>
                {i.text}</Typography>
              {i.detail && <Typography variant="body2" color={i.status === 'failed' ? 'error' : 'text.secondary'} mt={.5}>{i.detail}</Typography>}
            </Box>
          </Stack>
        </CardContent></Card>; })}
    </Stack>
    <LoadMore show={items.length < total} loading={more} onClick={() => { setMore(true); load(items.length); }}/>
    <BulkBar count={sel.count} noun="mensagem(ns) selecionada(s)" onClear={sel.clear}>
      <Button size="small" variant="outlined" onClick={() => act('retry')}>Tentar de novo</Button>
      <Button size="small" variant="outlined" onClick={() => act('ignore')}>Ignorar</Button>
    </BulkBar>
  </Box>;
}

function TodayTab() {
  const [rows, setRows] = useState<Today[] | null>(null), [error, setError] = useState('');
  const load = useCallback(() => api.get<Today[]>('/telegram/today').then(r => { setRows(r.data); setError(''); })
    .catch(e => setError(apiError(e, 'Não foi possível carregar a distribuição de hoje.'))), []);
  useEffect(() => { load(); const t = setInterval(load, 20000); return () => clearInterval(t); }, [load]);
  const at = (iso: string | null) => iso ? new Date(iso).toLocaleString('pt-BR', {weekday: 'short', hour: '2-digit', minute: '2-digit'}) : 'sem horário livre';
  return <Box>
    <Feedback error={error} onRetry={load} onClose={() => setError('')}/>
    <Loading show={rows === null && !error}/>
    {rows?.length === 0 && <Empty text="Nenhum canal está no modo &quot;Como campanha&quot;. Edite um canal e escolha juntar as ofertas do dia."/>}
    <Grid container spacing={2}>
      {rows?.map(r => <Grid item xs={12} md={6} key={r.group}><Card variant="outlined"><CardContent>
        <Stack direction="row" justifyContent="space-between" alignItems="baseline" gap={1} flexWrap="wrap">
          <Typography variant="h6" fontWeight={700}>{r.group}</Typography>
          <Button size="small" component={Link} to={`/queue?tab=scheduled&group=${encodeURIComponent(r.group)}`}>Ver na Fila</Button>
        </Stack>
        <Stack direction="row" gap={1} mt={1} flexWrap="wrap">
          <Chip color="info" label={`${r.ready} esperando horário`}/>
          <Chip color="success" label={`${r.queued_today} na fila hoje`}/>
        </Stack>
        <Meta items={[`Próximo horário livre: ${at(r.next_slot)}`, `Agenda: ${r.start_hour}h às ${r.end_hour}h, até ${r.max_per_day}/dia, a cada ${r.gap_minutes} min`,
          `De: ${r.sources.join(', ')}`]}/>
      </CardContent></Card></Grid>)}
    </Grid>
  </Box>;
}

type Stores = {shopee: {configured: boolean}; amazon: {configured: boolean; tag: string}};

/** Shopee e Amazon: chaves e tag ficam no .env do servidor; aqui só o aviso e o teste de conexão da Shopee. */
function StoresStatus() {
  const [stores, setStores] = useState<Stores | null>(null), [busy, setBusy] = useState(false);
  const [note, setNote] = useState(''), [error, setError] = useState('');
  useEffect(() => { api.get<Stores>('/stores').then(r => setStores(r.data)).catch(() => {}); }, []);
  if (!stores) return null;
  const test = async () => {
    setBusy(true); setNote(''); setError('');
    try { const r = await api.post<{sample: string}>('/stores/shopee/test'); setNote(`Conexão com a Shopee funcionando${r.data.sample ? ` (ex.: ${r.data.sample})` : ''}.`); }
    catch (e) { setError(apiError(e, 'Falhou o teste da API da Shopee.')); }
    finally { setBusy(false); }
  };
  const {shopee, amazon} = stores;
  return <Stack gap={1} mb={2}>
    <Alert severity={shopee.configured ? (error ? 'error' : 'success') : 'warning'}
      action={shopee.configured ? <Button size="small" color="inherit" disabled={busy} onClick={test}>{busy ? 'Testando…' : 'Testar'}</Button> : undefined}>
      {shopee.configured
        ? error || note || 'Shopee ligada: as ofertas da Shopee saem com o seu link de afiliado (gerado pela API oficial), e o preço é conferido antes de cada envio.'
        : 'Shopee desligada: as ofertas da Shopee ficam de fora até as chaves da API (SHOPEE_APP_ID e SHOPEE_APP_SECRET) estarem no .env do servidor.'}
    </Alert>
    <Alert severity={amazon.configured ? 'success' : 'warning'}>
      {amazon.configured
        ? `Amazon ligada com a tag ${amazon.tag}: o link sai com a sua tag, o preço é lido no seu Chrome antes do envio e a mensagem leva o horário em que ele foi visto.`
        : 'Amazon desligada: as ofertas da Amazon ficam de fora até a sua tag de Associados (AMAZON_TAG, ex.: seunome-20) estar no .env do servidor.'}
    </Alert>
  </Stack>;
}

export default function TelegramPage() {
  const [tab, setTab] = useState<'sources' | 'today' | 'items'>('sources');
  return <Box>
    <PageHeader title="Copiar ofertas" description="Canais do Telegram e grupos do WhatsApp copiados para os seus grupos, com o seu link e o seu modelo."/>
    <StoresStatus/>
    <Tabs value={tab} onChange={(_, v) => setTab(v)} sx={{mb: 2}}>
      <Tab value="sources" label="Canais"/><Tab value="today" label="Distribuição de hoje"/><Tab value="items" label="Mensagens recebidas"/>
    </Tabs>
    {tab === 'sources' ? <SourcesTab/> : tab === 'today' ? <TodayTab/> : <ItemsTab/>}
  </Box>;
}
