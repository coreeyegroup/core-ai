ALTER TABLE project_agents ADD COLUMN project_agent_instructions text NOT NULL DEFAULT '' CHECK (char_length(project_agent_instructions) <= 2000);
ALTER TABLE runs ADD COLUMN project_agent_context text NOT NULL DEFAULT '';
ALTER TABLE chat_generations ADD COLUMN project_agent_context text NOT NULL DEFAULT '';
