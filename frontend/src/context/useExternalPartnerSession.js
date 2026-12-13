import { useEffect, useMemo, useState } from "react";
import { getAuthToken, getExternalPartnerModules } from "../api";
import { usesExternalPartnerAccess } from "../utils/platformAccess";

export default function useExternalPartnerSession(account, appReady) {
  const [snapshot, setSnapshot] = useState(null);
  const token = usesExternalPartnerAccess(account) ? getAuthToken() : "";
  const identity = token && `${account.organization_id}:${account.id}:${token}`;

  useEffect(() => {
    if (!identity || !appReady) return undefined;
    let active = true;
    let request = null;
    const refresh = () => {
      request?.abort();
      const current = new AbortController();
      request = current;
      getExternalPartnerModules(current.signal)
        .then(({ data }) => {
          if (active && !current.signal.aborted) {
            setSnapshot({ identity, modules: data?.modules ?? {}, failed: false });
          }
        })
        .catch((error) => {
          if (!active || current.signal.aborted) return;
          // A pre-feature API has no endpoint. It never grants partner equipment.
          const legacy = error?.response?.status === 404;
          setSnapshot({ identity, modules: legacy ? undefined : {}, failed: !legacy });
        });
    };
    refresh();
    window.addEventListener("focus", refresh);
    window.addEventListener("external-partner-access-changed", refresh);
    return () => {
      active = false;
      request?.abort();
      window.removeEventListener("focus", refresh);
      window.removeEventListener("external-partner-access-changed", refresh);
    };
  }, [identity, appReady]);

  return useMemo(() => {
    if (!identity) return account;
    const ready = snapshot?.identity === identity;
    return {
      ...account,
      partnerModules: ready ? snapshot.modules : {},
      partnerAccessLoading: !ready,
      partnerAccessFailed: ready && snapshot.failed,
    };
  }, [account, identity, snapshot]);
}
