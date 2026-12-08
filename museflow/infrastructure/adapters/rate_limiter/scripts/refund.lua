-- Gives one hit back, taken before its outcome was known.
-- KEYS[1]: the key of the limit (see gcra.lua).
-- ARGV: interval (microseconds).
-- Returns 0.

local time = redis.call('TIME')
local now = tonumber(time[1]) * 1000000 + tonumber(time[2])
local interval = tonumber(ARGV[1])

local tat = tonumber(redis.call('GET', KEYS[1]))
if not tat then
    return 0
end

-- One interval earlier, never before now: an empty queue is deleted, as it would have expired
local new_tat = tat - interval
if new_tat <= now then
    redis.call('DEL', KEYS[1])
else
    redis.call('SET', KEYS[1], string.format('%.0f', new_tat), 'PX', math.ceil((new_tat - now) / 1000))
end
return 0
