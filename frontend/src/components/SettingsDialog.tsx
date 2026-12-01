/** 设置对话框：Gate API 凭证（脱敏回显、secret 只写不读）、连接测试、实盘总开关。 */
import { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";
import { PlugZap } from "lucide-react";
import { api, type ExchangeSettings } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent,
  AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog";

export default function SettingsDialog({ open, onOpenChange }: {
  open: boolean;
  onOpenChange: (v: boolean) => void;
}) {
  const [view, setView] = useState<ExchangeSettings | null>(null);
  const [apiKey, setApiKey] = useState("");
  const [secret, setSecret] = useState("");
  const [sandbox, setSandbox] = useState(false);
  const [busy, setBusy] = useState(false);
  const [testMsg, setTestMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [confirmLive, setConfirmLive] = useState(false);

  const load = useCallback(async () => {
    try {
      const v = await api.exchangeSettings();
      setView(v);
      setSandbox(v.sandbox);
    } catch {
      toast.error("无法读取设置");
    }
  }, []);

  useEffect(() => {
    if (open) {
      load();
      setApiKey(""); setSecret(""); setTestMsg(null);
    }
  }, [open, load]);

  const save = async () => {
    setBusy(true);
    try {
      const v = await api.saveExchangeSettings({ api_key: apiKey, api_secret: secret, sandbox });
      setView(v); setApiKey(""); setSecret("");
      toast.success("已保存，立即生效（无需重启）");
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "保存失败");
    } finally {
      setBusy(false);
    }
  };

  const test = async () => {
    setBusy(true); setTestMsg(null);
    try {
      const r = await api.testExchange();
      setTestMsg(r.ok
        ? { ok: true, text: `连接成功 · 合约账户权益 ${r.equity?.toFixed(2)} USDT${r.sandbox ? "（测试网）" : ""}` }
        : { ok: false, text: r.error || "连接失败" });
    } catch (e) {
      setTestMsg({ ok: false, text: e instanceof Error ? e.message : "连接失败" });
    } finally {
      setBusy(false);
    }
  };

  const toggleLive = async (enabled: boolean) => {
    setBusy(true);
    try {
      const v = await api.setLiveEnabled(enabled);
      setView(v);
      toast.success(enabled ? "实盘总开关已开启：执行器将下真实订单" : "已切回 DRY-RUN");
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "操作失败");
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[90dvh] overflow-y-auto p-4 sm:max-w-md sm:p-6">
        <DialogHeader>
          <DialogTitle className="text-sm tracking-[0.15em]">SETTINGS / 设置</DialogTitle>
        </DialogHeader>

        <div className="space-y-4">
          {/* 交易所凭证 */}
          <div className="space-y-3">
            <div className="section-label">GATE.IO 合约凭证</div>
            {view && (
              <div className="text-[11px] text-muted-foreground">
                当前：{view.has_key ? <span className="num text-foreground">{view.api_key_masked}</span> : "未配置"}
                {view.has_secret && " · 密钥已保存"}
                {view.sandbox && <span className="ml-1 text-warn">· 测试网</span>}
              </div>
            )}
            <div className="space-y-1.5">
              <Label className="text-[11px]">API Key</Label>
              <Input value={apiKey} onChange={(e) => setApiKey(e.target.value)}
                     placeholder={view?.has_key ? "留空并保存 = 清除；填新值 = 替换" : "输入 Gate API Key"}
                     className="h-8 font-mono text-xs" autoComplete="off" />
            </div>
            <div className="space-y-1.5">
              <Label className="text-[11px]">API Secret</Label>
              <Input type="password" value={secret} onChange={(e) => setSecret(e.target.value)}
                     placeholder={view?.has_secret ? "已保存，留空保持不变" : "输入 Gate API Secret"}
                     className="h-8 font-mono text-xs" autoComplete="new-password" />
            </div>
            <label className="flex cursor-pointer items-center gap-2 text-[11px] text-muted-foreground">
              <input type="checkbox" checked={sandbox} onChange={(e) => setSandbox(e.target.checked)}
                     className="accent-primary" />
              使用 Gate 测试网（sandbox）
            </label>
            <p className="text-[10px] leading-relaxed text-muted-foreground">
              建议 key 仅开「合约交易」权限、关闭提现、绑定 IP 白名单。
              密钥只写不读，保存在本地 SQLite（单用户自用口径）。
            </p>
            <div className="flex gap-2">
              <Button size="sm" className="h-7 text-[11px]" onClick={save} disabled={busy}>保存凭证</Button>
              <Button size="sm" variant="outline" className="h-7 text-[11px]" onClick={test} disabled={busy}>
                <PlugZap size={12} className="mr-1" />测试连接
              </Button>
            </div>
            {testMsg && (
              <div className={`text-[11px] ${testMsg.ok ? "text-up" : "text-down"}`}>{testMsg.text}</div>
            )}
          </div>

          {/* 实盘总开关 */}
          <div className="space-y-2 border-t border-border pt-3">
            <div className="section-label">实盘总开关</div>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="flex items-center gap-1.5 text-[11px]">
                <span className={view?.live_enabled ? "led-warn" : "led-off"} />
                {view?.live_enabled ? "实盘已启用：执行器下真实订单" : "DRY-RUN：全部模拟成交"}
              </span>
              {view?.live_enabled ? (
                <Button size="sm" variant="outline" className="h-7 text-[11px]"
                        onClick={() => toggleLive(false)} disabled={busy}>切回 DRY-RUN</Button>
              ) : (
                <Button size="sm" variant="outline"
                        className="h-7 border-warn/40 text-[11px] text-warn hover:bg-warn/10"
                        onClick={() => setConfirmLive(true)} disabled={busy}>开启实盘</Button>
              )}
            </div>
          </div>
        </div>
      </DialogContent>

      {/* 开启实盘二次确认 */}
      <AlertDialog open={confirmLive} onOpenChange={setConfirmLive}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle className="text-sm">确认开启真实下单？</AlertDialogTitle>
            <AlertDialogDescription className="text-xs leading-relaxed">
              开启后，运行中的执行器将在信号触发时向 Gate.io 提交<strong>真实订单</strong>，
              产生真实盈亏。请确认：已保存凭证并测试连接成功、先用小资金验证、
              服务器能持续运行不错过 K 线收盘。
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel className="h-8 text-xs">取消</AlertDialogCancel>
            <AlertDialogAction className="h-8 bg-warn text-xs text-black hover:bg-warn/80"
                               onClick={() => toggleLive(true)}>确认开启实盘</AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </Dialog>
  );
}
