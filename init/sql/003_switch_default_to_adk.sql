DELETE FROM review_type_agent_definitions
WHERE review_type_id = 'technical-architecture' AND review_type_version = '1.0.0'
  AND agent_definition_pk IN (
    SELECT agent_definition_pk FROM agent_definitions
    WHERE agent_id = 'content-reviewer' AND version = '1.0.0'
      AND json_extract(definition, '$.agent_backend') = 'openclaw'
  );
