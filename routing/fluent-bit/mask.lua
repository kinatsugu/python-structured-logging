function mask_email(tag, timestamp, record)
  if type(record["email"]) ~= "string" then
    return 0, timestamp, record
  end
  record["email"] = string.gsub(record["email"], "^[^@]+", "***")
  return 2, timestamp, record
end
