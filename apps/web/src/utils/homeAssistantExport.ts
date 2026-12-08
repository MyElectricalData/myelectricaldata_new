import type { HomeAssistantConfig } from '@/api/export'

/**
 * Règles d'activation de l'export Home Assistant, alignées sur l'exporteur backend (MED-169).
 *
 * MQTT Discovery n'est effectif que coché ET avec un broker ; l'Energy Dashboard que coché ET avec
 * l'URL et le jeton Home Assistant. Une case absente vaut cochée, comme côté backend.
 */

const filled = (value: string | undefined | null) => (value ?? '').trim() !== ''

export function isMqttEffective(cfg: Pick<HomeAssistantConfig, 'mqtt_enabled' | 'mqtt_broker'> | undefined | null): boolean {
  return !!cfg && cfg.mqtt_enabled !== false && filled(cfg.mqtt_broker)
}

export function isEnergyEffective(
  cfg: Pick<HomeAssistantConfig, 'energy_enabled' | 'ha_url' | 'ha_token'> | undefined | null,
): boolean {
  return !!cfg && cfg.energy_enabled !== false && filled(cfg.ha_url) && filled(cfg.ha_token)
}

export type HaSubmitCheck =
  | { ok: false; error: string }
  | { ok: true; warning: string | null }

/** Contrôle du formulaire avant enregistrement : erreur si rien n'est exportable, avertissement si MQTT est coché sans broker */
export function checkHaSubmit(
  cfg: Pick<HomeAssistantConfig, 'mqtt_enabled' | 'mqtt_broker' | 'energy_enabled' | 'ha_url' | 'ha_token'>,
): HaSubmitCheck {
  const mqtt = isMqttEffective(cfg)
  const energy = isEnergyEffective(cfg)
  if (!mqtt && !energy) {
    return {
      ok: false,
      error:
        "Veuillez configurer au moins MQTT Discovery (case cochée et broker) ou l'Energy Dashboard (case cochée, URL et jeton)",
    }
  }
  if (cfg.mqtt_enabled !== false && !mqtt) {
    return {
      ok: true,
      warning: "MQTT Discovery est coché sans broker : seul l'Energy Dashboard sera exporté",
    }
  }
  return { ok: true, warning: null }
}
