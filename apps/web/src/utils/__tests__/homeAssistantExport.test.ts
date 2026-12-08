import { describe, expect, it } from 'vitest'
import { checkHaSubmit, isEnergyEffective, isMqttEffective } from '../homeAssistantExport'

const HA = { ha_url: 'http://ha.local:8123', ha_token: 'jeton' }

describe('isMqttEffective (MED-169)', () => {
  it('exige la case et un broker non vide, la case absente vaut cochée', () => {
    expect(isMqttEffective({ mqtt_broker: 'broker' })).toBe(true)
    expect(isMqttEffective({ mqtt_enabled: true, mqtt_broker: 'broker' })).toBe(true)
    expect(isMqttEffective({ mqtt_enabled: false, mqtt_broker: 'broker' })).toBe(false)
    expect(isMqttEffective({ mqtt_enabled: true, mqtt_broker: '  ' })).toBe(false)
    expect(isMqttEffective({ mqtt_enabled: true })).toBe(false)
    expect(isMqttEffective(undefined)).toBe(false)
  })
})

describe('isEnergyEffective (MED-169)', () => {
  it('exige la case, l URL et le jeton', () => {
    expect(isEnergyEffective(HA)).toBe(true)
    expect(isEnergyEffective({ ...HA, energy_enabled: false })).toBe(false)
    expect(isEnergyEffective({ ha_url: HA.ha_url })).toBe(false)
    expect(isEnergyEffective(null)).toBe(false)
  })
})

describe('checkHaSubmit (MED-169)', () => {
  it('avertit sans bloquer quand MQTT est coché sans broker et que l Energy Dashboard est configuré', () => {
    const check = checkHaSubmit({ mqtt_enabled: true, mqtt_broker: '', energy_enabled: true, ...HA })
    expect(check.ok).toBe(true)
    expect(check.ok && check.warning).toMatch(/sans broker/)
  })

  it('enregistre sans avertir quand MQTT est décoché', () => {
    expect(checkHaSubmit({ mqtt_enabled: false, mqtt_broker: '', energy_enabled: true, ...HA })).toEqual({ ok: true, warning: null })
  })

  it('enregistre sans avertir avec MQTT seul', () => {
    expect(checkHaSubmit({ mqtt_enabled: true, mqtt_broker: 'broker', energy_enabled: true, ha_url: '', ha_token: '' })).toEqual({ ok: true, warning: null })
  })

  it('refuse quand rien n est exportable, cases décochées comprises', () => {
    expect(checkHaSubmit({ mqtt_enabled: true, mqtt_broker: '', energy_enabled: true, ha_url: '', ha_token: '' }).ok).toBe(false)
    expect(checkHaSubmit({ mqtt_enabled: false, mqtt_broker: 'broker', energy_enabled: false, ...HA }).ok).toBe(false)
  })
})
