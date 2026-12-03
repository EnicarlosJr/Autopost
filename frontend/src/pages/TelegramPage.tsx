import {useCallback, useEffect, useState} from 'react';
import {Link} from 'react-router-dom';
import {Alert, Autocomplete, Box, Button, Card, CardContent, Checkbox, Chip, Dialog, DialogActions, DialogContent, DialogTitle, FormControlLabel,
  Grid, MenuItem, Stack, Switch, Tab, Tabs, TextField, Typography} from '@mui/material';
import {api, apiError, getPage} from '../services/api';
import {extensionStatus, readWhatsAppGroup} from '../services/sender';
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
  last_24h: Record<string, number>; mode: 'instant' | 'daily'; read_log: ReadEntry[]; last_read_at: string | null; late_minutes: number | null};
type ReadEntry = {at: string; ok: boolean; text: string};
type Today = {group: string; received: number; ready: number; queued_today: number; reading: number; skipped: number; failed: number;
  sources: {id: number; title: string; kind: string; mode: string; active: boolean}[]; daily: boolean; next_slot: string | null; max_per_day: number;
  gap_minutes: number; start_hour: number; end_hour: number};
type SentTo = {group: string; status: string; at: string | null; publication_id: number};
type Item = {id: number; source_id: number; source: string; text: string; link: string; product_url: string; status: string; detail: string;
  attempts: number; product_id: number | null; publication_ids: number[]; sent_to: SentTo[]; created_at: string};
type Draft = Omit<Source, 'id' | 'last_checked_at' | 'last_error' | 'last_result' | 'last_24h' | 'read_log' | 'last_read_at' | 'late_minutes'> & {id?: number};

const EMPTY: Draft = {kind: 'public', channel: '', title: '', groups: [], active: true, max_per_day: 20, gap_minutes: 15, start_hour: 8, end_hour: 22,
  block_words: 'réplica\nusado\nrecondicionado', mode: 'daily'};
const STATUS: Record<string, [string, 'default' | 'success' | 'warning' | 'error' | 'info']> = {
  waiting: ['Esperando leitura', 'info'], capturing: ['Lendo no Chrome', 'info'], ready: ['Esperando horário do grupo', 'info'], queued: ['Na fila do WhatsApp', 'success'],
  skipped: ['Não copiada', 'default'], failed: ['Falhou', 'error']};
const HOURS = Array.from({length: 25}, (_, h) => h);
const PUB_STATUS: Record<string, [string, 'default' | 'success' | 'warning' | 'error' | 'info']> = {
  sent: ['enviada', 'success'], scheduled: ['agendada', 'info'], approved: ['pronta', 'info'], pending: ['na fila', 'info'],
  awaiting_approval: ['esperando aprovação', 'warning'], sending: ['enviando', 'info'], paused: ['pausada', 'warning'],
  failed: ['falhou', 'error'], cancelled: ['cancelada', 'default']};
const clock = (iso: string | null) => iso ? new Date(iso).toLocaleString('pt-BR', {day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit'}) : '';

/** Confirmação de cada leitura: quando rodou e o que achou (ou o erro). */
function ReadLog({source}: {source: Source}) {
  const [open, setOpen] = useState(false);
  const late = source.late_minutes;
  return <Box mt={.75}>
    {late != null && <Alert severity="warning" sx={{mb: 1}}>{source.kind === 'whatsapp'
      ? `Sem leitura há ${late} min (o normal é a cada 5 min). Confira se o Chrome está aberto com a extensão do Autopost e o WhatsApp Web, ou clique em "Ler agora".`
      : `Sem leitura há ${late} min (o normal é a cada 2 min). Confira se o servidor está no ar.`}</Alert>}
    <Typography variant="body2" color={source.last_error ? 'error' : 'text.secondary'}>
      {source.last_error ? `Última leitura falhou ${timeAgo(source.read_log[0]?.at ?? source.last_checked_at)}: ${source.last_error}`
        : `Lido ${timeAgo(source.last_read_at)}${source.last_result ? `: ${source.last_result}` : ''}.`}
      {source.read_log.length > 0 && <Button size="small" sx={{ml: 1}} onClick={() => setOpen(!open)}>
        {open ? 'Esconder leituras' : `Ver últimas ${source.read_log.length} leituras`}</Button>}</Typography>
    {open && <Box component="ul" sx={{m: 0, mt: .5, pl: 2.5}}>
      {source.read_log.map((e, n) => <Typography component="li" key={n} variant="body2" color={e.ok ? 'text.secondary' : 'error'}>
        <b>{clock(e.at)}</b> {e.ok ? '✓' : '✗'} {e.text}</Typography>)}</Box>}
  </Box>;
}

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
      <Grid item xs={12}><Alert severity="info">Só links do Mercado Livre são copiados. O texto do canal não é usado: a mensagem sai com o seu modelo,
        o seu #publi e o seu link de afiliado, gerado no seu Chrome antes do envio. As mensagens que já estavam no canal ficam de fora.</Alert></Grid>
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
    const {id, last_checked_at, last_error, last_result, last_24h, read_log, last_read_at, late_minutes, ...rest} = s; // eslint-disable-line @typescript-eslint/no-unused-vars
    return {...rest, ...patch};
  };
  const [readingId, setReadingId] = useState<number | null>(null);
  const check = async (s: Source) => {
    setError(''); setNotice('');
    if (s.kind === 'whatsapp') {
      // A extensão lê o grupo agora e devolve o resultado: a confirmação aparece aqui mesmo.
      setReadingId(s.id);
      try {
        const r = await readWhatsAppGroup(s.id);
        if (r.read && r.ok) setNotice(`"${s.title}" lido agora: ${r.result}.`);
        else if (r.read) setError(`"${s.title}": a leitura falhou. ${r.result || ''}`);
        else setError(r.error || `"${s.title}" não foi lido agora. Tente de novo em alguns segundos.`);
      } catch (e) {
        // Sem a extensão neste navegador: pede a leitura e a extensão do outro computador lê em até 30 s.
        await api.post(`/telegram/sources/${s.id}/check`).catch(() => {});
        setNotice(`${(e as Error).message} Pedi a leitura: a extensão (onde estiver aberta) lê "${s.title}" em até 30 segundos.`);
      } finally { setReadingId(null); }
      load(); return;
    }
    try {
      const {data} = await api.post<{created: number; error: string; waiting_extension?: boolean}>(`/telegram/sources/${s.id}/check`);
      if (data.error) setError(data.error);
      else if (data.waiting_extension) setNotice(`"${s.title}": a extensão abre o grupo no WhatsApp Web em até 30 segundos.`);
      else setNotice(`"${s.title}" lido agora: ${(data as {result?: string}).result || `${data.created} oferta(s) nova(s)`}.`);
    } catch (e) { setError(apiError(e, 'Não foi possível ler o canal.')); }
    load();
  };
  const chosen = sources.filter(s => sel.has(s.id));
  const bulk = async (kind: 'on' | 'off' | 'delete') => {
    if (kind === 'delete' && !await confirm.ask(`Excluir ${chosen.length} canal(is)?`,
      'O histórico das mensagens recebidas desses canais é apagado. As publicações já criadas continuam na Fila.', 'Excluir canais')) return;
    if (kind === 'off' && !await confirm.ask(`Pausar ${chosen.length} canal(is)?`,
      'Eles param de ser lidos e nada novo deles vai para os grupos. O que já está na Fila continua.', 'Pausar a cópia')) return;
    if (kind === 'on' && !await confirm.ask(`Ativar ${chosen.length} canal(is)?`,
      'A leitura volta e as ofertas novas vão para os grupos de destino. As mensagens do período pausado ficam de fora.', 'Ativar a cópia')) return;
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
            <ReadLog source={s}/>
          </Box>
          <Stack direction="row" spacing={1} alignItems="flex-start" flexWrap="wrap" useFlexGap>
            <Button size="small" variant="outlined" disabled={!s.active || readingId !== null} onClick={() => check(s)}>
              {readingId === s.id ? 'Lendo o grupo…' : 'Ler agora'}</Button>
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

function ItemsList({group}: {group: string}) {
  const [items, setItems] = useState<Item[]>([]), [total, setTotal] = useState(0), [status, setStatus] = useState('');
  const [today, setToday] = useState(true);
  const [loading, setLoading] = useState(true), [more, setMore] = useState(false), [error, setError] = useState(''), [notice, setNotice] = useState('');
  const sel = useSelection(); const confirm = useConfirm();
  const params = {status: status || undefined, group: group || undefined, today: today || undefined};
  const load = useCallback(async (offset = 0) => {
    try {
      const page = await getPage<Item>('/telegram/items', {status: status || undefined, group: group || undefined, today: today || undefined, limit: 50, offset});
      setItems(old => offset ? [...old, ...page.items] : page.items); setTotal(page.total); setError('');
    } catch (e) { setError(apiError(e, 'Não foi possível carregar as mensagens.')); }
    finally { setLoading(false); setMore(false); }
  }, [status, group, today]);
  useEffect(() => { setLoading(true); sel.clear(); load(); }, [load]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { const t = setInterval(() => load(), 30000); return () => clearInterval(t); }, [load]);
  const act = async (kind: 'retry' | 'ignore') => {
    const ok = kind === 'retry'
      ? await confirm.ask(`Ler de novo ${sel.count} mensagem(ns)?`, 'As que falharam ou ficaram de fora voltam para a leitura e, se forem do Mercado Livre, vão para os grupos como uma oferta nova.', 'Ler de novo')
      : await confirm.ask(`Ignorar ${sel.count} mensagem(ns)?`, 'As que ainda esperam leitura ou horário não vão para nenhum grupo. As que já estão na Fila continuam lá.', 'Ignorar mensagens');
    if (!ok) return;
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
      <FormControlLabel control={<Switch checked={today} onChange={e => setToday(e.target.checked)}/>} label="Só de hoje"/>
      <Typography variant="body2" color="text.secondary">{total} mensagem(ns)</Typography>
    </Stack>
    <Feedback error={error} notice={notice} onRetry={() => load()} onClose={() => { setError(''); setNotice(''); }}/>
    <Loading show={loading}/>
    {!loading && !items.length && <Empty text={group ? `Nenhuma mensagem para "${group}"${today ? ' hoje' : ''}.` : 'Nenhuma oferta recebida ainda.'}/>}
    {items.length > 0 && <SelectAll total={items.length} selected={pageIds.filter(sel.has).length} onAll={() => sel.add(pageIds)} onNone={sel.clear}/>}
    <SelectMatching pageCount={items.length} pageSelected={items.length > 0 && pageIds.every(sel.has)} selected={sel.count} total={total} noun="mensagens"
      onSelectAll={async () => sel.setAll(await fetchAllIds('/telegram/items', params))} onClear={sel.clear}/>
    <Stack spacing={1.25}>
      {items.map(i => { const [label, color] = STATUS[i.status] ?? [i.status, 'default'];
        const mine = group ? i.sent_to.filter(t => t.group.toLowerCase() === group.toLowerCase()) : i.sent_to;
        return <Card key={i.id} variant="outlined" sx={{borderColor: sel.has(i.id) ? 'primary.main' : undefined}}><CardContent sx={{py: 1.5, '&:last-child': {pb: 1.5}}}>
          <Stack direction="row" gap={1.5} alignItems="flex-start">
            <Checkbox checked={sel.has(i.id)} onChange={() => sel.toggle(i.id)} sx={{m: -1}} inputProps={{'aria-label': 'Selecionar mensagem'}}/>
            <Box flex={1} minWidth={0}>
              <Stack direction="row" gap={1} alignItems="center" flexWrap="wrap">
                {mine.length ? mine.map(t => { const [pl, pc] = PUB_STATUS[t.status] ?? [t.status, 'default'];
                  return <Chip key={t.publication_id} size="small" color={pc} label={`${group ? '' : `${t.group}: `}${pl}${t.at ? ` ${clock(t.at)}` : ''}`}/>; })
                  : <Chip size="small" color={color} label={label}/>}
                <Typography variant="caption" color="text.secondary">{i.source} · {timeAgo(i.created_at)}</Typography>
                {i.product_id && <Button size="small" component={Link} to={`/queue${group ? `?group=${encodeURIComponent(group)}` : ''}`}>Ver na Fila</Button>}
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
      <Button size="small" variant="outlined" onClick={() => act('retry')}>Ler de novo</Button>
      <Button size="small" variant="outlined" onClick={() => act('ignore')}>Ignorar</Button>
    </BulkBar>
    {confirm.dialog}
  </Box>;
}

/** Distribuição: cada grupo de destino com a sua agenda e as mensagens que recebeu (de todos os canais). */
function DistributionTab() {
  const [rows, setRows] = useState<Today[] | null>(null), [error, setError] = useState(''), [group, setGroup] = useState('');
  const load = useCallback(() => api.get<Today[]>('/telegram/today').then(r => { setRows(r.data); setError(''); })
    .catch(e => setError(apiError(e, 'Não foi possível carregar a distribuição.'))), []);
  useEffect(() => { load(); const t = setInterval(load, 20000); return () => clearInterval(t); }, [load]);
  useEffect(() => { if (rows?.length && !group) setGroup(rows[0].group); }, [rows, group]);
  const at = (iso: string | null) => iso ? new Date(iso).toLocaleString('pt-BR', {weekday: 'short', hour: '2-digit', minute: '2-digit'}) : 'sem horário livre';
  const r = rows?.find(x => x.group === group);
  return <Box>
    <Feedback error={error} onRetry={load} onClose={() => setError('')}/>
    <Loading show={rows === null && !error}/>
    {rows?.length === 0 && <Empty text="Nenhum canal copiado ainda. Adicione um canal na aba Canais."/>}
    {rows && rows.length > 0 && <Stack direction="row" gap={1} flexWrap="wrap" mb={2}>
      {rows.map(x => <Chip key={x.group} clickable color={x.group === group ? 'primary' : 'default'} variant={x.group === group ? 'filled' : 'outlined'}
        onClick={() => setGroup(x.group)} label={`${x.group} · ${x.queued_today}/${x.received}`}/>)}
      <Chip clickable color={group === '*' ? 'primary' : 'default'} variant={group === '*' ? 'filled' : 'outlined'} onClick={() => setGroup('*')}
        label="Todas as mensagens"/>
    </Stack>}
    {r && <Card variant="outlined" sx={{mb: 2}}><CardContent>
      <Stack direction="row" justifyContent="space-between" alignItems="baseline" gap={1} flexWrap="wrap">
        <Typography variant="h6" fontWeight={700}>{r.group}</Typography>
        <Button size="small" component={Link} to={`/queue?tab=scheduled&group=${encodeURIComponent(r.group)}`}>Ver na Fila</Button>
      </Stack>
      <Stack direction="row" gap={1} mt={1} flexWrap="wrap">
        <Chip label={`${r.received} recebida(s) hoje`}/>
        <Chip color="success" label={`${r.queued_today} na fila do grupo`}/>
        {r.ready > 0 && <Chip color="info" label={`${r.ready} esperando horário`}/>}
        {r.reading > 0 && <Chip color="info" label={`${r.reading} em leitura`}/>}
        {r.skipped > 0 && <Chip label={`${r.skipped} não copiada(s)`}/>}
        {r.failed > 0 && <Chip color="error" label={`${r.failed} falha(s)`}/>}
      </Stack>
      <Meta items={[r.daily && `Próximo horário livre: ${at(r.next_slot)}`, `Agenda: ${r.start_hour}h às ${r.end_hour}h, até ${r.max_per_day}/dia, a cada ${r.gap_minutes} min`,
        `De: ${r.sources.map(s => `${s.title} (${s.mode === 'daily' ? 'como campanha' : 'na hora'}${s.active ? '' : ', pausado'})`).join(', ')}`]}/>
    </CardContent></Card>}
    {group && <ItemsList key={group} group={group === '*' ? '' : group}/>}
  </Box>;
}

export default function TelegramPage() {
  const [tab, setTab] = useState<'sources' | 'today'>('sources');
  return <Box>
    <PageHeader title="Copiar ofertas" description="Canais do Telegram e grupos do WhatsApp copiados para os seus grupos, com o seu link e o seu modelo."/>
    <Tabs value={tab} onChange={(_, v) => setTab(v)} sx={{mb: 2}}>
      <Tab value="sources" label="Canais"/><Tab value="today" label="Distribuição e mensagens"/>
    </Tabs>
    {tab === 'sources' ? <SourcesTab/> : <DistributionTab/>}
  </Box>;
}
