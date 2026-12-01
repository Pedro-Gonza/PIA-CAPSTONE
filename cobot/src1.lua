-- Este módulo se utiliza para configurar E/S, variables, etc. El comando de movimiento no se puede llamar aquí.
-- Servidor MODBUS IP ADDRESS
--PLC_ip_address = "10.40.43.150"
--PLC_port = 502
--err, id = ModbusCreate(PLC_ip_address, PLC_port)
--while(true)
--do
--if err == 0 
--then
--    peticion = GetCoils(id,300,15)
--    SetCoils ( id,320,1,{banda} )    
--else
--  err, id = ModbusCreate(PLC_ip_address, PLC_port)
--end
--end

local function conectar()
  while true do
    local err, id = ModbusCreate(PLC_IP, PLC_PORT, PLC_UNIT, false)   -- false = Modbus TCP (red)
    if err == 0 then
      Log("Modbus: conectado al PLC " .. PLC_IP .. ":" .. PLC_PORT)
      return id
    end
    PLC_OK = false
    Log("Modbus: sin conexión con el PLC (err " .. tostring(err) .. "), reintentando")
    Wait(1000)
  end
end

local id = conectar()
local estado = "libre"       -- libre -> ejecutando -> confirmando -> libre

while true do
  local r = GetHoldRegs(id, REG_JOB, 8)                -- %MW230..%MW237
  if r == nil or r[8] == nil then
    PLC_OK = false
    ModbusClose(id)
    id = conectar()
  else
    PLC_OK = true
    local seq, done = r[5], r[7]

    if USAR_EN_MARCHA then
      local c = GetCoils(id, COIL_EN_MARCHA, 1)        -- FC01: coil %M0 EN_MARCHA
      EN_MARCHA = (c ~= nil and c[1] == 1)
    else
      EN_MARCHA = true
    end

    if estado == "libre" then
      if LISTO and not MODO_PRUEBA and EN_MARCHA and seq ~= 0 and seq ~= done then
        JOB_T, JOB_A1, JOB_A2, JOB_A3 = r[1], r[2], r[3], r[4]
        JOB_SEQ = seq
        PEDIDO = PEDIDO + 1                            -- al final: src0 lo toma cuando cambia
        estado = "ejecutando"
      end

    elseif estado == "ejecutando" then
      if ATENDIDO == PEDIDO then                        -- src0 terminó
        estado = "confirmando"
      end
    end

    if estado == "confirmando" then
      if seq ~= JOB_SEQ then
        -- el PLC se reinició o cambió de trabajo: esta confirmación ya no aplica
        Log("Modbus: el PLC cambió la secuencia (" .. JOB_SEQ .. " -> " .. seq .. "); no se confirma")
        estado = "libre"
      elseif done == JOB_SEQ then
        estado = "libre"                               -- el PLC ya recibió la confirmación
      else
        -- Primero el error y después el eco: el PLC nunca ve "terminado" sin el código correcto
        SetHoldRegs(id, REG_ERROR, 1, {HECHO_ERR})
        SetHoldRegs(id, REG_DONE, 1, {JOB_SEQ})
      end
    end
  end
  Wait(50)
end


